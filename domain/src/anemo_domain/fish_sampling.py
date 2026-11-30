"""Select indexed frames by presentation time, including the end of each search interval."""


def sample_indices(interval, frames, sample_fps=5):
    if sample_fps is None:
        yield from range(interval["start_frame"], interval["stop_frame"])
        return
    next_time = interval["start"]
    stop = interval["stop_frame"]
    for index in range(interval["start_frame"], stop):
        timestamp = frames[index]["time"]
        if timestamp >= next_time or index == stop - 1:
            yield index
            next_time = timestamp + 1 / sample_fps
