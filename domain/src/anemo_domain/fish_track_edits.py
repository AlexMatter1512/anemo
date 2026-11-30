"""Editable fish track geometry. Original detector observations keep their identities across edits."""

from itertools import zip_longest
from math import ceil
from pathlib import PurePosixPath

from anemo_domain import store as s


def observation_key(source, frame):
    return f"{source}:{frame}"


def padded_box(box, width, height):
    x0, y0, x1, y1 = box
    px, py = ceil((x1 - x0) * 0.1), ceil((y1 - y0) * 0.1)
    return [max(0, x0 - px), max(0, y0 - py), min(width, x1 + px), min(height, y1 + py)]


def fallback_crop(obs, source, manifest):
    frame = obs["frame"]
    x0, y0, x1, y1 = obs["box"]
    width, height = manifest["width"], manifest["height"]
    return {**obs, "id": f"{source}-{frame}", "time": manifest["frames"][frame]["time"],
            "source_track_id": source, "generated": True,
            "partial": x0 == 0 or y0 == 0 or x1 == width or y1 == height,
            "crop_box": padded_box(obs["box"], width, height)}


def prepare(data, video):
    """Make each original observation selectable, including those outside the detector's ranked set."""
    if "detection_tracks_key" in data:
        return
    manifest = None
    for track in data["tracks"]:
        source = track["id"]
        ranked = {crop["frame"]: crop for crop in track["candidates"]}
        for obs in track["observations"]:
            obs["source_track_id"] = source
            frame = obs["frame"]
            if frame in ranked:
                ranked[frame]["source_track_id"] = source
            else:
                if manifest is None:
                    manifest = s.read_json(f"{video['media_key']}/manifest.json")
                track["candidates"].append(fallback_crop(obs, source, manifest))


def store_geometry(db, build, data):
    original = data.setdefault("detection_tracks_key", build["tracks_key"])
    key = str(PurePosixPath(original).with_name(f"review-{s.uid()}.json"))
    s.write_json(key, data)
    db.execute("UPDATE fish_builds SET tracks_key=%s WHERE id=%s", (key, build["id"]))


def preview_url(bid, track, crop):
    source = crop.get("source_track_id", track["id"])
    if crop.get("generated"):
        return f"/api/fish-builds/{bid}/source-tracks/{source}/frames/{crop['frame']}.jpg"
    return f"/api/fish-builds/{bid}/crops/{source}/{crop['id']}.jpg"


def frame_views(bid, track, excluded):
    return sorted(({
        "observation_id": observation_key(c["source_track_id"], c["frame"]), "candidate_id": c["id"],
        "source_track_id": c["source_track_id"], "frame": c["frame"], "time": c["time"],
        "url": preview_url(bid, track, c), "partial": c["partial"], "box": c["box"], "score": c["score"],
        "geometry_source": c.get("geometry_source", "detector"),
        **{k: c[k] for k in ("detector_label", "model_id") if k in c},
        "excluded": c["frame"] in excluded,
    } for c in track["candidates"]), key=lambda view: (view["frame"], view["source_track_id"]))


def excluded_frames(data, decisions):
    excluded = set(data.get("excluded_frames", []))
    for track in data["tracks"]:
        choice = decisions.get(track["id"], {})
        if "kept_frames" in choice:
            kept = set(choice["kept_frames"])
            excluded.update(o["frame"] for o in track["observations"] if o["frame"] not in kept)
    return excluded


def select_views(track, excluded):
    eligible = [c for c in track["candidates"] if c["frame"] not in excluded]
    valid = {c["id"] for c in eligible}
    preferred = [cid for cid in track["selected"] if cid in valid]
    if preferred:
        return list(dict.fromkeys(preferred))[:3]
    ranked = sorted(eligible, key=lambda c: (c["partial"], c.get("generated", False),
                                              -(c.get("quality") or c.get("score") or 0)))
    return [c["id"] for c in ranked[:3]]


def allocate_track_id(data):
    if "next_track_id" in data:
        next_id = data["next_track_id"]
    else:
        origins = [o["source_track_id"] for t in data["tracks"] for o in t["observations"]]
        origins.extend(t["id"] for t in data["tracks"])
        next_id = 1 + max((int(i) for i in origins if i.isdecimal()), default=0)
    data["next_track_id"] = next_id + 1
    return str(next_id)


def move_observations(source, dest, ids):
    def transfer(rows):
        staying, moving = [], []
        for row in rows:
            key = observation_key(row["source_track_id"], row["frame"])
            (moving if key in ids else staying).append(row)
        if len(moving) != len(ids):
            raise s.Problem(404, "An observation no longer belongs to the selected track.")
        return staying, moving

    source["observations"], moved = transfer(source["observations"])
    source["candidates"], crops = transfer(source["candidates"])
    dest["observations"].extend(moved)
    dest["candidates"].extend(crops)
    dest["selected"].extend(c["id"] for c in crops if c["id"] in source["selected"])


def edit(data, decisions, *, action, track_ids=None, species=None, track_id=None,
         observation_id=None, observation_ids=None, target_track_id=None):
    tracks = {track["id"]: track for track in data["tracks"]}
    target = target_track_id
    if action == "move" and target is None:
        target = allocate_track_id(data)
        tracks[target] = {"id": target, "observations": [], "candidates": [], "selected": []}
    touched = track_ids if action == "merge" else [track_id, target] if action == "move" else [track_id]
    if len(set(touched)) != len(touched):
        raise s.Problem(422, "Choose distinct tracks.")
    if any(tid not in tracks for tid in touched):
        raise s.Problem(404, "One of the selected tracks no longer exists.")
    if any(decisions.get(tid, {}).get("decision") in {"discarded", "unknown"} for tid in touched):
        raise s.Problem(422, "Restore the track to crop review before editing it.")

    # Earlier clients kept per-track exclusions with their manual label. Carry those choices
    # into the edited geometry before membership changes, including frames shared by fish.
    excluded = excluded_frames(data, decisions)

    if action == "merge":
        names = {decisions[tid]["species"].casefold(): decisions[tid]["species"] for tid in touched
                 if tid in decisions and decisions[tid].get("species")}
        if len(names) > 1 and not species:
            raise s.Problem(422, "Choose one class name for tracks with different manual labels.")
        label = species or next(iter(names.values()), None)
        primary = tracks[touched[0]]
        defaults = zip_longest(*(tracks[tid]["selected"] for tid in touched))
        primary["selected"] = [cid for row in defaults for cid in row if cid is not None]
        for tid in touched[1:]:
            other = tracks.pop(tid)
            for key in ("observations", "candidates"):
                primary[key].extend(other[key])
            decisions.pop(tid, None)
        if label:
            decisions[primary["id"]] = {"decision": "accepted", "source": "human", "species": label,
                                        "kept_frames": []}
    elif action == "move":
        source = tracks[track_id]
        move_observations(source, tracks[target], set(observation_ids or [observation_id]))
        if not source["observations"]:
            del tracks[track_id]
            decisions.pop(track_id, None)
    else:
        source = tracks[track_id]
        ids = set(observation_ids or [observation_id])
        observations = {observation_key(o["source_track_id"], o["frame"]): o["frame"]
                        for o in source["observations"]}
        if not ids <= observations.keys():
            raise s.Problem(404, "An observation no longer belongs to the selected track.")
        frames = {observations[oid] for oid in ids}
        if action == "drop":
            excluded.update(frames)
        elif action == "restore_frame":
            excluded.difference_update(frames)
        else:
            raise ValueError("Unknown frame edit.")
        touched = [tid for tid, t in tracks.items() if any(o["frame"] in frames for o in t["observations"])]

    for tid, t in tracks.items():
        if tid in touched:
            t["observations"].sort(key=lambda o: (o["frame"], o["source_track_id"]))
            t["selected"] = select_views(t, excluded)
        if "kept_frames" in decisions.get(tid, {}):
            # Geometry owns exclusions now. Retain the complete set here so restore_frame
            # can re-enable a shared frame in every manually labelled track.
            decisions[tid]["kept_frames"] = sorted({o["frame"] for o in t["observations"]})
    data.update(tracks=list(tracks.values()), excluded_frames=sorted(excluded))
