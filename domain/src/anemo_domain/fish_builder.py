"""Durable crop and species decisions for a fish dataset build."""

import hashlib
import json
from collections import defaultdict

from anemo_domain import store as s

from . import datasets, fish_identification as identification, fish_track_edits as edits


JOB_STAGES = {"fish_detect": "detecting", "fish_identify": "classifying", "fish_motion": "measuring_motion",
              "fish_search": "detecting"}


def thumbnail_path(folder, track_id, crop_id):
    key = hashlib.sha256(json.dumps([track_id, crop_id]).encode()).hexdigest()
    return folder / "thumbnails" / f"{key}.jpg"


def job_status(db, job, status, message):
    params = json.loads(job["params"])
    bid = params["build_id"]
    guided_identification = job["kind"] == "fish_identify" and params["settings"].get("workflow") == "guided"
    recovering = status in ("failed", "cancelled") and (job["kind"] in ("fish_motion", "fish_search")
                                                         or guided_identification)
    if recovering:
        status = "crop_review"
    changed = db.execute(
        "UPDATE fish_builds SET status=%s,message=%s,revision=revision+1 WHERE id=%s AND job_id=%s",
        (status, message, bid, job["id"]),
    )
    if changed.rowcount and recovering and guided_identification:
        decisions = json.loads(s.one(db, "fish_builds", bid)["decisions"])
        db.execute("UPDATE fish_builds SET species_key=NULL,decisions=%s WHERE id=%s",
                   (json.dumps({tid: d for tid, d in decisions.items() if d.get("source") == "human"}), bid))
    return changed.rowcount == 1


def summary(build):
    settings = json.loads(build["settings"])
    settings.pop("motion_key", None)
    return {
        **{k: build[k] for k in ("id", "video_id", "name", "status", "revision", "job_id",
                                  "dataset_id", "message", "created_at")},
        **settings,
    }


def tracks(build):
    if not build["tracks_key"]:
        return []
    return s.read_json(build["tracks_key"])["tracks"]


def find_track(build, tid):
    for track in tracks(build):
        if track["id"] == tid:
            return track
    raise s.Problem(404, "This track does not belong to the build.")


def review_geometry(build, db):
    data = s.read_json(build["tracks_key"])
    edits.prepare(data, s.one(db, "videos", build["video_id"]))
    return data


def detail(build):
    from . import fish_steps
    selections = json.loads(build["selections"])
    crop_sources = json.loads(build["crop_sources"])
    decisions = json.loads(build["decisions"])
    predictions = {}
    if build["species_key"]:
        predictions = {t["id"]: t for t in s.read_json(build["species_key"])["tracks"]}
    with s.database() as db:
        individual = identification.jobs(db, build["id"])
    at_gate = build["status"] == "crop_review"
    data = s.read_json(build["tracks_key"]) if build["tracks_key"] else {"tracks": []}
    if at_gate and data["tracks"] and "detection_tracks_key" not in data:
        with s.database() as db:
            edits.prepare(data, s.one(db, "videos", build["video_id"]))
    excluded = edits.excluded_frames(data, decisions)
    result = []
    for track in data["tracks"]:
        tid = track["id"]
        decision = decisions.get(tid, {})
        selected = selections.get(tid, track["selected"])
        if at_gate and excluded and tid not in decisions:
            selected = edits.select_views({**track, "selected": selected}, excluded)
        prediction = predictions.get(tid, {}) if selected else {}
        job = individual.get(tid)
        if job and identification.evidence(track, selected, excluded) != job["evidence"]:
            job = None
        job_view = s.job_view(job) if job else {}
        params = json.loads(job["params"]) if job else {}
        job_settings = params.get("settings", {})
        if job:
            prediction = identification.result(job)
        if prediction and {v["id"] for v in prediction["per_crop"]} != set(selected):
            prediction = {}
        per_crop = {v["id"]: v["species"] for v in prediction.get("per_crop", [])}
        kept = decision.get("kept_frames")
        if kept is not None:
            kept = sorted(set(kept) - excluded)
        needs_review = build["status"] == "species_review" and tid not in decisions
        draft_key = None
        if needs_review:
            # A move can change the fish being labelled even if its three BioCLIP crops stay the same.
            members = sorted((o.get("source_track_id", tid), o["frame"]) for o in track["observations"]
                             if o["frame"] not in excluded)
            draft_key = hashlib.sha256(json.dumps([members, selected]).encode()).hexdigest()
        result.append({
            "id": tid,
            "observation_count": len(track["observations"]),
            "kept_frames": kept,
            **({"frames": edits.frame_views(build["id"], track, excluded)} if at_gate else {}),
            "candidates": [{
                **{k: c[k] for k in ("id", "frame", "time", "partial", "score")},
                **{k: c[k] for k in ("detector_label", "model_id") if k in c},
                "url": edits.preview_url(build["id"], track, c),
                "prediction": per_crop.get(c["id"]),
            } for c in track["candidates"] if c["frame"] not in excluded],
            "selected": selected,
            "crop_source": crop_sources.get(tid),
            "proposals": [{"name": p["species"], "common_name": p.get("common_name"),
                           "score": p["score"]} for p in prediction.get("top", [])],
            "agreement": prediction.get("agree", 0),
            "uncertain": bool(prediction) and uncertain(prediction, selected),
            "needs_review": needs_review, "draft_key": draft_key,
            "species": decision.get("species") or decision.get("restore_species"),
            "decision": decision.get("decision", "pending"),
            "source": decision.get("source"),
            "classification_origin": ("bioclip_review" if decision.get("identification_job_id") and decision.get("source") == "human"
                                      else "manual" if kept is not None else decision.get("source")),
            "identification_job_id": job_view.get("id"), "identification_status": job_view.get("status"),
            "identification_error": job_view.get("error"), "identification_message": job_view.get("message"),
            "identification_worker_roles": job_view.get("worker_roles", []),
            "identification_progress": job_view.get("progress"), "identification_crops": params.get("crop_ids", []),
            "identification_candidates": job_settings.get("species_candidates"),
            "identification_model_id": (job_settings.get("identification_model_id", identification.MODEL_ID)
                                        if job else prediction.get("identification_model_id")),
            "identification_provider": (job_settings.get("identification_provider")
                                        if job else prediction.get("identification_provider")),
        })
    settings = json.loads(build["settings"])
    intervals = fish_steps.intervals(build, data)
    if settings.get("workflow") == "guided":
        intervals = fish_steps.interval_coverage(intervals, data.get("detection_runs", []))
    return {**summary(build), "tracks": result, "excluded_frames": sorted(excluded),
            "motion_ready": bool(settings.get("motion_key") or intervals), "intervals": intervals,
            "detection_runs": [{k: v for k, v in run.items() if k != "result_key"}
                               for run in data.get("detection_runs", [])],
            "track_edits_key": build["tracks_key"] if "detection_tracks_key" in data else None}


def uncertain(prediction, selected):
    return (not prediction.get("top") or prediction.get("uncertain", False)
            or len(selected) < 2 or prediction["agree"] * 2 <= len(selected))


def enter(db, bid, status, message, *, job_id=None):
    db.execute(
        "UPDATE fish_builds SET status=%s,message=%s,job_id=%s,revision=revision+1 WHERE id=%s",
        (status, message, job_id, bid),
    )


def enqueue(db, build, kind, message, *, user_id, changed=None, model_id=identification.MODEL_ID, provider=None):
    video = s.one(db, "videos", build["video_id"])
    params = {"build_id": build["id"], "media": video["media_key"],
              "settings": json.loads(build["settings"])}
    if kind == "fish_identify":
        params["settings"]["identification_model_id"] = model_id
        if provider:
            params["settings"]["identification_provider"] = provider
        selected = json.loads(build["selections"])
        changed = list(selected) if changed is None else changed
        selection_key = f"inputs/{s.uid()}/crop-selection.json"
        s.write_json(selection_key, {k: selected[k] for k in changed})
        params.update(tracks_key=build["tracks_key"], selection_key=selection_key,
                      previous_species_key=build["species_key"])
    job = s.add_job(db, build["project_id"], kind, params, build["video_id"], user_id=user_id)
    enter(db, build["id"], JOB_STAGES[kind], message, job_id=job["id"])


def start(db, vid, name, settings, *, user_id):
    video = s.one(db, "videos", vid)
    if video["status"] != "ready" or not video["media_key"]:
        raise s.Problem(409, "Video preparation must finish first")
    if settings.get("workflow") == "guided":
        from .fish_steps import draft
        return draft(db, video, name, settings)
    bid = s.uid()
    db.execute(
        """INSERT INTO fish_builds(id,project_id,video_id,name,settings,status,created_at)
           VALUES (%s,%s,%s,%s,%s,'detecting',%s)""",
        (bid, video["project_id"], vid, name, json.dumps(settings), s.now()),
    )
    enqueue(db, s.one(db, "fish_builds", bid), "fish_detect", "Finding fish tracks", user_id=user_id)
    return s.one(db, "fish_builds", bid)


def require_review(db, bid, revision, *stages):
    build = s.one(db, "fish_builds", bid)
    if build["revision"] != revision or build["status"] not in stages:
        raise s.Problem(409, "This build has changed. Reload it before submitting a review.")
    return build


def save_track_decision(db, bid, tid, *, revision, action, species, kept_frames):
    """Resolve or restore one track while keeping the crop checkpoint open."""
    if action == "discard":
        discard_tracks(db, bid, revision, [tid])
        return
    build = require_review(db, bid, revision, "crop_review")
    data = s.read_json(build["tracks_key"])
    track = next((t for t in data["tracks"] if t["id"] == tid), None)
    if track is None:
        raise s.Problem(404, "This track does not belong to the build.")
    decisions = json.loads(build["decisions"])
    selections = json.loads(build["selections"])
    sources = json.loads(build["crop_sources"])
    prior = decisions.get(tid, {})
    if action == "approve":
        identification.approve(db, bid, tid, species, decisions)
    elif action == "restore":
        decisions.pop(tid, None)
        if prior.get("restore_species"):
            # Keep the human label independently of the identification job retired on discard.
            decisions[tid] = {"decision": "accepted", "source": "human", "species": prior["restore_species"],
                              "kept_frames": prior["kept_frames"]}
            selections[tid] = []
            sources[tid] = "human"
        elif not prior.get("identification_job_id"):
            selections.pop(tid, None)
            sources.pop(tid, None)
    else:
        observed = {obs["frame"] for obs in track["observations"]}
        frames = set(prior.get("kept_frames", observed)) if kept_frames is None else set(kept_frames)
        if kept_frames is not None and (not frames or len(frames) != len(kept_frames) or not frames <= observed):
            raise s.Problem(422, "Keep at least one distinct observed frame from this track.")
        decisions[tid] = {"decision": "accepted", "source": "human", "species": species,
                          "kept_frames": sorted(frames)}
        selections[tid] = []
        sources[tid] = "human"
    _save_track_review(db, bid, data, decisions, selections, sources)


def discard_tracks(db, bid, revision, track_ids):
    build = require_review(db, bid, revision, "crop_review")
    data = s.read_json(build["tracks_key"])
    tracks = {track["id"]: track for track in data["tracks"]}
    if not track_ids or len(set(track_ids)) != len(track_ids):
        raise s.Problem(422, "Choose distinct tracks to discard.")
    if not set(track_ids) <= tracks.keys():
        raise s.Problem(404, "One of the selected tracks no longer exists.")

    decisions = json.loads(build["decisions"])
    selections = json.loads(build["selections"])
    sources = json.loads(build["crop_sources"])
    active_ids = [tid for tid in track_ids if decisions.get(tid, {}).get("decision") != "discarded"]
    if not active_ids:
        return
    for tid in active_ids:
        prior = decisions.get(tid, {})
        choice = {"decision": "discarded", "source": "human"}
        if prior.get("decision") == "accepted" and prior.get("source") == "human" and prior.get("species"):
            kept_frames = prior.get("kept_frames")
            if kept_frames is None:
                kept_frames = sorted({obs["frame"] for obs in tracks[tid]["observations"]})
            choice.update(restore_species=prior["species"], kept_frames=kept_frames)
        decisions[tid] = choice
        selections[tid] = []
        sources[tid] = "human"
    _save_track_review(db, bid, data, decisions, selections, sources)


def _save_track_review(db, bid, data, decisions, selections, sources):
    identification.invalidate(db, bid, data, decisions, selections)
    db.execute("UPDATE fish_builds SET decisions=%s,selections=%s,crop_sources=%s,job_id=NULL,revision=revision+1 WHERE id=%s",
               (json.dumps(decisions), json.dumps(selections), json.dumps(sources), bid))


def edit_tracks(db, bid, revision, **change):
    if change["action"] == "discard":
        discard_tracks(db, bid, revision, change["track_ids"])
        return
    build = require_review(db, bid, revision, "crop_review")
    data = review_geometry(build, db)
    decisions = json.loads(build["decisions"])
    selections = json.loads(build["selections"])
    sources = json.loads(build["crop_sources"])
    for track in data["tracks"]:
        if track["id"] in selections and (track["id"] not in decisions or decisions[track["id"]].get("identification_job_id")):
            track["selected"] = selections[track["id"]].copy()
    edits.edit(data, decisions, **change)
    edits.store_geometry(db, build, data)
    remaining = {t["id"]: t for t in data["tracks"]}
    selections = {tid: remaining[tid]["selected"] for tid in selections if tid in remaining}
    selections.update({tid: [] for tid, choice in decisions.items() if not choice.get("identification_job_id")})
    identification.invalidate(db, bid, data, decisions, selections)
    sources = {tid: source for tid, source in sources.items() if tid in remaining}
    sources.update({tid: "human" for tid in decisions})
    db.execute("UPDATE fish_builds SET decisions=%s,selections=%s,crop_sources=%s,job_id=NULL,revision=revision+1 WHERE id=%s",
               (json.dumps(decisions), json.dumps(selections), json.dumps(sources), bid))


def record_crops(db, build, updates, *, source, user_id, discarded=(), excluded_tracks=(),
                 model_id=identification.MODEL_ID, provider=None):
    selections = json.loads(build["selections"])
    decisions = json.loads(build["decisions"])
    crop_sources = json.loads(build["crop_sources"])
    previous = {row["id"]: row for row in s.read_json(build["species_key"])["tracks"]} if build["species_key"] else {}
    changed = []
    for tid, ids in updates.items():
        prior = previous.get(tid, {})
        same_model = (prior.get("identification_provider"), prior.get("identification_model_id", identification.MODEL_ID)) == (
            provider, model_id,
        )
        if build["species_key"] and same_model and ids and set(ids) == set(selections.get(tid, [])):
            continue
        if ids:
            decisions.pop(tid, None)
        else:
            decision = "discarded" if tid in discarded else "unknown"
            decisions[tid] = {"decision": decision, "source": source, "reason": "No selected crops"}
            if tid in excluded_tracks and tid not in discarded:
                decisions[tid].update(source="automatic", reason="All observed frames excluded")
        selections[tid] = ids
        crop_sources[tid] = source
        changed.append(tid)
    if not changed:
        return
    db.execute("UPDATE fish_builds SET selections=%s,crop_sources=%s,decisions=%s WHERE id=%s",
               (json.dumps(selections), json.dumps(crop_sources), json.dumps(decisions), build["id"]))
    current = s.one(db, "fish_builds", build["id"])
    if any(selections[tid] for tid in changed):
        enqueue(db, current, "fish_identify", "Identifying selected fish crops",
                user_id=user_id, changed=changed, model_id=model_id, provider=provider)
    elif build["species_key"]:
        settle_species(db, current)
    else:
        finish(db, current)


def review_crops(db, bid, revision, selections, discarded, *, user_id, identify=True, settings=None,
                 model_id=identification.MODEL_ID, provider=None):
    build = require_review(db, bid, revision, "crop_review", "species_review")
    if (settings or not identify) and build["status"] != "crop_review":
        raise s.Problem(409, "Choose identification settings in crop review.")
    if settings:
        if "species_review" in settings and settings["species_review"] is None:
            raise s.Problem(422, "Choose a species review policy.")
        db.execute("UPDATE fish_builds SET settings=%s WHERE id=%s",
                   (json.dumps({**json.loads(build["settings"]), **settings}), bid))
        build = s.one(db, "fish_builds", bid)
    data = review_geometry(build, db) if build["status"] == "crop_review" else s.read_json(build["tracks_key"])
    decisions = json.loads(build["decisions"])
    excluded = edits.excluded_frames(data, decisions)
    choices = {t["id"]: {v["id"] for v in t["candidates"] if v["frame"] not in excluded} for t in data["tracks"]}
    if build["status"] == "crop_review":
        if not identify:
            pending = choices.keys() - decisions.keys()
            if not selections.keys() <= pending or not discarded <= pending:
                raise s.Problem(422, "Submit decisions for tracks in this build awaiting review.")
            selections = {tid: [] for tid in pending}
        for tid in choices.keys() - decisions.keys():
            if not choices[tid]:
                selections.setdefault(tid, [])
        if selections.keys() != choices.keys() - decisions.keys():
            raise s.Problem(422, "Submit crop selections for all tracks still awaiting review.")
        if not selections and not discarded:
            finish(db, build)
            return
    elif any("kept_frames" in decisions.get(tid, {}) for tid in selections):
        raise s.Problem(422, "Manually classified tracks already have a final label and frame selection.")
    if not selections or not selections.keys() <= choices.keys():
        raise s.Problem(422, "Select one or more tracks from this build.")
    if not discarded <= {tid for tid, ids in selections.items() if not ids}:
        raise s.Problem(422, "A track marked as a false detection cannot have selected crops.")
    for tid, ids in selections.items():
        if len(ids) > 3 or len(set(ids)) != len(ids) or not set(ids) <= choices[tid]:
            raise s.Problem(422, "Choose up to three distinct crops belonging to the same track.")
    for tid, row in identification.jobs(db, bid).items():
        if tid in selections:
            identification.remove(db, bid, tid, row)
    # An unranked observation may be chosen directly, without a preceding geometry edit.
    # Freeze its crop coordinates with the inference input so retries use identical evidence.
    if "detection_tracks_key" not in data and any(
        c.get("generated") and c["id"] in selections.get(t["id"], [])
        for t in data["tracks"] for c in t["candidates"]
    ):
        edits.store_geometry(db, build, data)
        build = s.one(db, "fish_builds", bid)
    record_crops(db, build, selections, source="human", user_id=user_id, discarded=discarded,
                 excluded_tracks={tid for tid, ids in choices.items() if not ids}, model_id=model_id, provider=provider)


def after_detection(db, build, key, *, user_id):
    tracks_key = f"{key}/tracks.json"
    db.execute("UPDATE fish_builds SET tracks_key=%s WHERE id=%s", (tracks_key, build["id"]))
    build = s.one(db, "fish_builds", build["id"])
    detections = tracks(build)
    if not detections:
        enter(db, build["id"], "empty", "No fish tracks were found in the selected footage.")
    elif json.loads(build["settings"])["crop_review"] == "review":
        enter(db, build["id"], "crop_review", "Edit tracks and choose crops for identification.")
    else:
        record_crops(db, build, {t["id"]: t["selected"] for t in detections},
                     source="automatic", user_id=user_id)


def after_identification(db, build, key):
    db.execute("UPDATE fish_builds SET species_key=%s WHERE id=%s", (f"{key}/species.json", build["id"]))
    settle_species(db, s.one(db, "fish_builds", build["id"]))


def reopen_crops(db, bid, revision):
    build = require_review(db, bid, revision, "species_review")
    # Existing model proposals describe the old track grouping. The next
    # identification job takes its inputs from the edited track selections.
    decisions = {tid: d for tid, d in json.loads(build["decisions"]).items()
                 if d.get("source") == "human"}
    db.execute("UPDATE fish_builds SET species_key=NULL,decisions=%s WHERE id=%s",
               (json.dumps(decisions), bid))
    enter(db, bid, "crop_review", "Edit tracks and choose crops for identification.")


def settle_species(db, build):
    predictions = {t["id"]: t for t in s.read_json(build["species_key"])["tracks"]}
    selections = json.loads(build["selections"])
    decisions = json.loads(build["decisions"])
    policy = json.loads(build["settings"])["species_review"]
    pending = 0
    for tid, selected in selections.items():
        if not selected or tid in decisions:
            continue
        prediction = predictions.get(tid, {})
        low_agreement = uncertain(prediction, selected)
        if policy == "review" or (policy == "uncertain" and low_agreement):
            pending += 1
        elif not prediction.get("top") or (policy == "auto_confident" and low_agreement):
            decisions[tid] = {"decision": "unknown", "source": "automatic"}
        else:
            decisions[tid] = {"decision": "accepted", "species": prediction["top"][0]["species"],
                              "source": "automatic"}
    db.execute("UPDATE fish_builds SET decisions=%s WHERE id=%s", (json.dumps(decisions), build["id"]))
    if pending:
        enter(db, build["id"], "species_review", f"Review species for {pending} fish track(s).")
    else:
        finish(db, s.one(db, "fish_builds", build["id"]))


def review_species(db, bid, revision, changes):
    build = require_review(db, bid, revision, "species_review")
    decisions = json.loads(build["decisions"])
    selections = json.loads(build["selections"])
    if changes.keys() != selections.keys() - decisions.keys():
        raise s.Problem(422, "Provide a decision for every fish track awaiting species review.")
    for tid, change in changes.items():
        decisions[tid] = {**change, "source": "human"}
    db.execute("UPDATE fish_builds SET decisions=%s WHERE id=%s", (json.dumps(decisions), bid))
    finish(db, s.one(db, "fish_builds", bid))


def finish(db, build, *, publish_policy=None):
    """Only sampled positive frames with a resolved decision for every detection can be labeled."""
    decisions = json.loads(build["decisions"])
    by_frame = defaultdict(list)
    data = s.read_json(build["tracks_key"])
    excluded = edits.excluded_frames(data, decisions)
    unresolved = excluded.copy()
    for track in data["tracks"]:
        tid = track["id"]
        choice = decisions[tid]
        if "kept_frames" in choice:
            choice["kept_frames"] = sorted(set(choice["kept_frames"]) - excluded)
        for obs in track["observations"]:
            index = obs["frame"]
            if choice["decision"] == "accepted":
                by_frame[index].append((tid, obs, choice["species"]))
            elif choice["decision"] != "discarded":
                unresolved.add(index)
    eligible = sorted(by_frame.keys() - unresolved)
    if not eligible:
        enter(db, build["id"], "empty", "No frames with a retained fish label are eligible for publication.")
        return

    # Resolve human overrides to the existing project classes, preserving their names and IDs.
    existing = s.rows(db, "SELECT id,name FROM classes WHERE project_id=%s", (build["project_id"],))
    classes = {c["name"].casefold(): c for c in existing}
    new_classes = []
    used = {}
    frames = []
    geometry = set()
    for index in eligible:
        boxes = []
        for tid, obs, name in by_frame[index]:
            canonical = name.casefold()
            if canonical not in classes:
                classes[canonical] = {"id": s.uid(), "name": name}
                new_classes.append(classes[canonical])
            cls = classes[canonical]
            used[canonical] = cls
            origin = obs.get("geometry_source", "detector")
            geometry.add(origin)
            box = {"class_id": cls["id"], "xyxy": obs["box"], "track_id": tid}
            if origin == "sam":
                box.update(geometry_source=origin, source_track_id=obs["source_track_id"])
            boxes.append(box)
        frames.append({"index": index, "boxes": boxes})
    v = s.one(db, "videos", build["video_id"])
    did = s.uid()
    snapshot = {
        "format": "fish-boxes-v1", "id": did, "source_hash": v["source_hash"], "media": v["media_key"],
        "classes": list(used.values()), "frames": frames,
        "provenance": {"build_id": build["id"], "tracks_key": build["tracks_key"],
                       "species_key": build["species_key"], "settings": json.loads(build["settings"]),
                       "selections": json.loads(build["selections"]), "crop_sources": json.loads(build["crop_sources"]),
                       "decisions": decisions,
                       "detection_tracks_key": data.get("detection_tracks_key", build["tracks_key"]),
                       "excluded_frames": sorted(excluded),
                       "geometry": next(iter(geometry)) if len(geometry) == 1 else "mixed",
                       **({"sam_sources": data["sam_sources"]} if data.get("sam_sources") else {}),
                       "excluded_unresolved_frames": len(unresolved)},
    }
    status = "completed"
    message = f"Published {len(frames)} labeled frames across {len(used)} species."
    try:
        datasets.validate_dataset([snapshot], read_json=s.read_json)
    except datasets.DatasetSplitError as exc:
        status = "needs_footage"
        message = f"Published the labeled frames. {exc} Combine this version with other footage when training."
    except ValueError as exc:
        enter(db, build["id"], "empty", f"Could not publish the dataset. {exc}")
        return
    with db.cursor() as cursor:
        cursor.executemany("INSERT INTO classes VALUES (%s,%s,%s)",
                           [(c["id"], build["project_id"], c["name"]) for c in new_classes])
    individual = identification.jobs(db, build["id"])
    if publish_policy is not None:
        snapshot["provenance"]["publish_policy"] = publish_policy
    if individual:
        snapshot["provenance"]["track_identifications"] = {
            tid: {"job_id": row["id"], "species_key": f"{row['result_key']}/species.json",
                  "crop_ids": json.loads(row["params"])["crop_ids"],
                  "species_candidates": json.loads(row["params"])["settings"]["species_candidates"]}
            for tid, row in individual.items() if row["status"] == "completed"
        }
    key = f"datasets/{did}/snapshot.json"
    s.write_json(key, snapshot)
    db.execute("INSERT INTO datasets VALUES (%s,%s,%s,%s,%s,%s,%s)",
               (did, build["project_id"], build["video_id"], build["name"], key, len(frames), s.now()))
    db.execute("UPDATE fish_builds SET dataset_id=%s WHERE id=%s", (did, build["id"]))
    enter(db, build["id"], status, message)
