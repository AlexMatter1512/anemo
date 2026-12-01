"""Independent species identification jobs and approval of track-level evidence."""

import hashlib
import json

from anemo_domain import store as s

from . import fish_track_edits as edits


MODEL_ID = "bioclip-2"


def jobs(db, bid):
    rows = s.rows(db, """SELECT t.track_id,t.evidence,j.* FROM fish_track_identifications t
                        JOIN jobs j ON j.id=t.job_id WHERE t.build_id=%s""", (bid,))
    return {row["track_id"]: row for row in rows}


def evidence(track, selected, excluded):
    members = sorted((o.get("source_track_id", track["id"]), o["frame"], o["box"])
                     for o in track["observations"] if o["frame"] not in excluded)
    # Multiplicity and box geometry matter even when two fish share a video frame.
    return hashlib.sha256(json.dumps([members, sorted(selected)], separators=(",", ":")).encode()).hexdigest()


def remove(db, bid, tid, row):
    db.execute("DELETE FROM fish_track_identifications WHERE build_id=%s AND track_id=%s", (bid, tid))
    db.execute("""UPDATE jobs SET status='cancelled',error='Track evidence superseded',dispatched=0
                  WHERE id=%s AND status IN ('queued','running')""", (row["id"],))


def invalidate(db, bid, data, decisions, selections):
    """Apply geometry and label edits atomically with retiring affected jobs."""
    tracks = {t["id"]: t for t in data["tracks"]}
    excluded = edits.excluded_frames(data, decisions)
    for tid, row in jobs(db, bid).items():
        track = tracks.get(tid)
        choice = decisions.get(tid, {})
        approved = choice.get("identification_job_id") == row["id"]
        if (track is not None and (not choice or approved)
                and evidence(track, selections.get(tid, track["selected"]), excluded) == row["evidence"]):
            continue
        remove(db, bid, tid, row)
        if approved and track is not None:
            # An explicit human label follows the edited group. Its previous model result does not.
            choice.pop("identification_job_id", None)
            choice["kept_frames"] = sorted({o["frame"] for o in track["observations"]})
            selections[tid] = []


def start(db, bid, revision, selections, model_id=MODEL_ID, *, user_id, provider=None, **options):
    from . import fish_builder as builder

    build = builder.require_review(db, bid, revision, "crop_review")
    data = builder.review_geometry(build, db)
    tracks = {track["id"]: track for track in data["tracks"]}
    decisions = json.loads(build["decisions"])
    excluded = edits.excluded_frames(data, decisions)
    current = jobs(db, bid)
    selected = json.loads(build["selections"])
    sources = json.loads(build["crop_sources"])
    video = s.one(db, "videos", build["video_id"])
    settings = {
        "identification_model_id": model_id,
        "species_candidates": options.get("species_candidates", json.loads(build["settings"]).get("species_candidates")),
    }
    if provider:
        settings["identification_provider"] = provider
    prepared = []
    for tid, ids in selections.items():
        track = tracks.get(tid)
        if track is None or tid in decisions:
            raise s.Problem(422, "Choose tracks still awaiting a label.")
        candidates = {c["id"]: c for c in track["candidates"] if c["frame"] not in excluded}
        if not 1 <= len(ids) <= 3 or len(set(ids)) != len(ids) or not set(ids) <= candidates.keys():
            raise s.Problem(422, "Choose one to three distinct retained crops from each track.")
        fingerprint = evidence(track, ids, excluded)
        old = current.get(tid)
        if old and old["evidence"] == fingerprint and old["status"] in ("queued", "running", "completed"):
            previous = json.loads(old["params"])["settings"]
            if {"identification_model_id": MODEL_ID, **previous} == settings:
                # Bulk identification can reuse an outstanding or completed result for this evidence.
                continue
        prepared.append((tid, ids, [candidates[cid] for cid in ids], fingerprint))
    if not prepared:
        return
    if "detection_tracks_key" not in data and any(c.get("generated") for _, _, crops, _ in prepared for c in crops):
        edits.store_geometry(db, build, data)
    for tid, ids, crops, fingerprint in prepared:
        if tid in current:
            remove(db, bid, tid, current[tid])
        key = f"inputs/{s.uid()}/species-track.json" if provider else f"inputs/{s.uid()}/bioclip-track.json"
        s.write_json(key, {"id": tid, "selected": ids, "candidates": crops})
        params = {"build_id": bid, "track_id": tid, "track_key": key, "crop_ids": ids,
                  "media": video["media_key"], "settings": settings}
        job = s.add_job(db, build["project_id"], "fish_identify_track", params, build["video_id"],
                        user_id=user_id)
        db.execute("INSERT INTO fish_track_identifications VALUES (%s,%s,%s,%s)", (bid, tid, job["id"], fingerprint))
        selected[tid] = ids
        sources[tid] = "human"
    db.execute("UPDATE fish_builds SET selections=%s,crop_sources=%s,revision=revision+1 WHERE id=%s",
               (json.dumps(selected), json.dumps(sources), bid))


def result(row):
    if row["status"] != "completed" or not row["result_key"]:
        return {}
    params = json.loads(row["params"])
    predictions = s.read_json(f"{row['result_key']}/species.json")["tracks"]
    for prediction in predictions:
        if (prediction["id"] == params["track_id"] and
                {c["id"] for c in prediction["per_crop"]} == set(params["crop_ids"])):
            return prediction
    return {}


def current_job(db, job):
    params = json.loads(job["params"])
    build = s.one(db, "fish_builds", params["build_id"])
    if build["status"] not in ("crop_review", "detecting", "measuring_motion"):
        return False
    tid = params["track_id"]
    stamp = db.execute("SELECT evidence FROM fish_track_identifications WHERE build_id=%s AND track_id=%s AND job_id=%s",
                       (build["id"], tid, job["id"])).fetchone()
    if stamp is None:
        return False
    data = s.read_json(build["tracks_key"])
    track = next((t for t in data["tracks"] if t["id"] == tid), None)
    selected = json.loads(build["selections"]).get(tid, [])
    return (track is not None
            and evidence(track, selected, edits.excluded_frames(data, json.loads(build["decisions"]))) == stamp["evidence"])


def approve(db, bid, tid, species, decisions):
    row = jobs(db, bid).get(tid)
    if not row or not current_job(db, row) or not result(row).get("top"):
        raise s.Problem(409, "Identify this track's current crops before approving a proposal.")
    decisions[tid] = {"decision": "accepted", "source": "human", "species": species, "identification_job_id": row["id"]}


def publish(db, bid, revision, policy):
    from . import fish_builder as builder

    build = builder.require_review(db, bid, revision, "crop_review")
    selected = json.loads(build["selections"])
    decisions = json.loads(build["decisions"])
    data = s.read_json(build["tracks_key"])
    invalidate(db, bid, data, decisions, selected)
    current = jobs(db, bid)
    if any(row["status"] in ("queued", "running") for row in current.values()):
        raise s.Problem(409, "Wait for the active track identifications to finish, or cancel them before publishing.")
    for t in data["tracks"]:
        tid = t["id"]
        if tid in decisions:
            continue
        row = current.get(tid)
        prediction = result(row) if row else {}
        if prediction.get("top") and (policy == "auto" or
                                      (policy in ("auto_confident", "uncertain") and not builder.uncertain(prediction, selected[tid]))):
            decisions[tid] = {"decision": "accepted", "source": "automatic", "species": prediction["top"][0]["species"],
                              "identification_job_id": row["id"]}
        else:
            decisions[tid] = {"decision": "unknown", "source": "automatic", "reason": "No approved label"}
    db.execute("UPDATE fish_builds SET decisions=%s,selections=%s WHERE id=%s", (json.dumps(decisions), json.dumps(selected), bid))
    builder.finish(db, s.one(db, "fish_builds", bid), publish_policy=policy)
    if not s.one(db, "fish_builds", bid)["dataset_id"]:
        raise s.Problem(422, "No frames are eligible. Label a retained track and resolve any unidentified fish on its frames.")
