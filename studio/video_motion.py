"""Start and read motion analysis independently of fish dataset builds."""

from anemo_domain import store


def _ready_video(db, video_id: str) -> dict:
    video = store.one(db, "videos", video_id)
    if video["status"] != "ready" or not video["media_key"]:
        raise store.Problem(409, "Video preparation must finish first.")
    return video


def queue(video_id: str, *, user_id: str) -> dict:
    with store.database(write=True) as db:
        video = _ready_video(db, video_id)
        active = db.execute(
            """SELECT * FROM jobs WHERE video_id=%s AND kind='video_motion'
               AND status IN ('queued','running') LIMIT 1""",
            (video_id,),
        ).fetchone()
        if active is not None:
            return active
        return store.add_job(db, video["project_id"], "video_motion",
                             {"media": video["media_key"], "settings": {"interval_scope": "all"}},
                             video_id, user_id=user_id)


def latest_motion_run(db, video_id: str) -> dict | None:
    return db.execute(
        """SELECT id, result_key FROM jobs WHERE video_id=%s AND kind IN ('video_motion','fish_motion')
           AND status='completed' AND result_key IS NOT NULL
           ORDER BY created_at DESC NULLS LAST, id DESC LIMIT 1""",
        (video_id,),
    ).fetchone()


def timeline(video_id: str) -> dict | None:
    with store.database() as db:
        _ready_video(db, video_id)
        run = latest_motion_run(db, video_id)
    if run is None:
        return None
    try:
        result = store.read_json(f"{run['result_key']}/timeline.json")
    except FileNotFoundError:
        raise store.ArtifactMissing("The motion analysis artifact does not exist.") from None
    return {name: result[name] for name in ("motion", "intervals", "interval_count", "frame_count", "duration")}
