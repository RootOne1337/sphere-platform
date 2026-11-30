"""Keep a bounded sample of the real JPEGs received by walking navigation."""
import json
import math
import re
import time
import zipfile
from io import BytesIO

import cv2
import numpy as np


def walking_history(folder, revision):
    # Camera surveys can rotate out JPGs. Keep the last eight walking routes
    # available from their much smaller journals independently of image retention.
    archives = {p.stem.rsplit("-", 1)[-1]: p for p in (folder / "walk-frame-samples").glob("*.zip")}
    journals = sorted((p for p in folder.glob("*.jsonl") if re.fullmatch(r"[0-9a-f]{24}", p.stem)),
                      key=lambda path: path.stat().st_mtime, reverse=True)
    history = []
    for journal in journals:
        attempt = journal.stem
        try:
            with journal.open("rb") as log:
                head = json.loads(log.readline(8192))
                if head.get("mode") != "walk":
                    continue
                recorded_revision = head.get("mapRevision")
                if not recorded_revision and attempt in archives:
                    with zipfile.ZipFile(archives[attempt]) as package:
                        recorded_revision = json.loads(package.read("frames.json"))["mapRevision"]
                if recorded_revision != revision:
                    continue
                rows = log.read(3 * 1024 * 1024).splitlines()
        except (OSError, ValueError, KeyError, zipfile.BadZipFile):
            continue
        trace, segment, route, remaining, outcome = [], [], [], None, None
        seconds = 0
        for line in rows:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            seconds = max(seconds, row.get("t", head["t"]) - head["t"])
            if row.get("path"):
                route = row["path"]
            if row.get("remaining") is not None:
                remaining = row["remaining"]
            if row.get("reason") in {
                "arrived", "no_motion", "menu_backdrop", "walk_start_not_on_pavement",
                "walk_path_unavailable", "walk_surface_unconfirmed",
            } and row.get("event") is None:
                outcome = row["reason"]
            if row.get("event") == "pause" and segment:
                trace.append(segment)
                segment = []
            eye = (row.get("pose") or {}).get("eye")
            if eye and row.get("event") is None:
                if segment and math.dist(segment[-1], eye) > 5:
                    trace.append(segment)
                    segment = []
                if not segment or math.dist(segment[-1], eye) >= .75:
                    segment.append(eye)
        if segment:
            trace.append(segment)
        distance = sum(math.dist(a[:2], b[:2]) for line in trace for a,b in zip(line,line[1:]))
        history.append(dict(
            attempt=attempt, endedUnix=journal.stat().st_mtime, duration=round(seconds),
            goal=head.get("goal"), path=route, trace=trace, distance=round(distance, 1),
            remaining=remaining, outcome=outcome or ("position_unknown" if not route else "stopped"),
        ))
        if len(history) == 8:
            break
    return history


def walking_attempt_bundle(folder, attempt):
    if not re.fullmatch(r"[0-9a-f]{24}", attempt):
        return None
    journal = folder / (attempt + ".jsonl")
    if not journal.is_file():
        return None
    limit = 2 * 1024 * 1024
    with journal.open("rb") as file:
        head = file.readline()
        file.seek(0, 2)
        truncated = file.tell() > limit
        if truncated:
            file.seek(-limit, 2)
            file.readline()
            log = head + file.read(limit)
        else:
            file.seek(0)
            log = file.read(limit)
    buffer = BytesIO()
    frames = next(iter(sorted((folder/"walk-frame-samples").glob(f"*-{attempt}.zip"), reverse=True)), None)
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as out:
        out.writestr("navigation.jsonl", log.rsplit(b"\n", 1)[0] + b"\n" if b"\n" in log else log)
        count = 0
        if frames:
            try:
                with zipfile.ZipFile(frames) as archive:
                    manifest = json.loads(archive.read("frames.json"))
                    rows = manifest["frames"][:8]
                    for row in rows:
                        image = row["file"]
                        info = archive.getinfo(image)
                        if re.fullmatch(r"frame-0[0-7]\.jpg", image) and info.file_size <= 2 * 1024 * 1024:
                            out.writestr("frames/" + image, archive.read(info), compress_type=zipfile.ZIP_STORED)
                            count += 1
                    out.writestr("frames/frames.json", json.dumps(manifest))
            except (OSError, ValueError, KeyError, zipfile.BadZipFile):
                pass
        out.writestr("report.json", json.dumps(dict(attempt=attempt, frames=count, journalTruncated=truncated)))
    return buffer.getvalue()


class WalkFrameArchive:
    def __init__(self, log, revision, writer):
        self.path = log.parent / "walk-frame-samples" / f"{time.time_ns():020d}-{log.stem}.zip"
        self.revision = revision
        self.writer = writer
        self.job = None
        self.frames = []
        self.pinned = set()
        self.last = float("-inf")
        self.started = None
        self.last_tracked = None
        self.step_requested_at = None

    def note_tracking(self, raw, gray, sequence, media, now, verified, *, step_requested=False):
        if step_requested:
            self.step_requested_at = now
        after_step = self.step_requested_at is not None and 0 <= now - self.step_requested_at <= 1.2
        if verified:
            if "tracking_lost" not in self.pinned or (after_step and "step_tracking_lost" not in self.pinned):
                self.last_tracked = raw, gray, sequence, media, now
        elif self.last_tracked is not None:
            previous_raw, previous_gray, previous_sequence, previous_media, previous_now = self.last_tracked
            self.last_tracked = None
            self.observe(previous_raw, previous_gray, previous_sequence, previous_media,
                         "before_tracking_loss", previous_now, pin=True)
            self.observe(raw, gray, sequence, media, "tracking_lost", now, pin=True)
            if after_step and 0 < now - previous_now <= 1.2 and 0 < media - previous_media <= 1.2:
                self.observe(previous_raw, previous_gray, previous_sequence, previous_media,
                             "before_step_tracking_loss", previous_now, pin=True)
                self.observe(raw, gray, sequence, media, "step_tracking_lost", now, pin=True)

    def observe(self, raw, gray, sequence, media, stage, now, *, pin=False):
        if pin and stage in self.pinned:
            return
        if not pin and self.job and not self.job.done():
            return
        if not pin and now - self.last < (4 if len(self.frames) == 8 else 0.6):
            return
        if len(raw) > 2 * 1024 * 1024:
            return
        if self.started is None:
            self.started = now
        thumb = cv2.resize(gray, (48, 27), interpolation=cv2.INTER_AREA)
        if not pin and any(row["stage"] == stage and cv2.absdiff(thumb, old).mean() < 5 for old, row, _ in self.frames):
            return
        if pin:
            for i, (old, record, jpeg) in enumerate(self.frames):
                if jpeg == raw and record["stage"] in self.pinned and record["sequence"] == sequence and record["mediaTime"] == media:
                    self.pinned.add(stage)
                    self.frames[i] = old, dict(record, stages=[*record.get("stages",[record["stage"]]), stage]), jpeg
                    self.schedule_write()
                    return
            self.frames = [frame for frame in self.frames if frame[1]["stage"] in self.pinned or frame[2] != raw]
            self.pinned.add(stage)
        if len(self.frames) == 8:
            candidates = [i for i, (_, row, _) in enumerate(self.frames) if row["stage"] not in self.pinned]
            if not candidates:
                return
            if stage == "search" and not pin and len(candidates) > 1:
                # Keep the start and favor a diverse sweep instead of keeping
                # the first several nearly identical camera views forever.
                def redundancy(index):
                    frame = self.frames[index][0]
                    alternatives = [other for i, (other, _, _) in enumerate(self.frames) if i != index]
                    return min(cv2.absdiff(frame, other).mean() for other in (*alternatives, thumb))

                del self.frames[min(candidates[1:], key=redundancy)]
            else:
                del self.frames[candidates[max(0, len(candidates) - 2)]]
        self.frames.append((thumb, dict(sequence=sequence, mediaTime=media, stage=stage,
                                       receivedMs=round(1000 * (now - self.started))), raw))
        self.last = max(self.last, now)
        self.schedule_write()

    def schedule_write(self):
        timeline = sorted(self.frames, key=lambda item: item[1]["receivedMs"])
        self.job = self.writer.submit(self.write, [(row, jpeg) for _, row, jpeg in timeline])

    def write(self, frames):
        target = self.path
        pending = target.with_suffix(".part")
        try:
            target.parent.mkdir(exist_ok=True)
            with zipfile.ZipFile(pending, "w", compression=zipfile.ZIP_STORED) as out:
                records = []
                for index, (row, jpeg) in enumerate(frames):
                    name = f"frame-{index:02}.jpg"
                    out.writestr(name, jpeg)
                    records.append(dict(file=name, **row))
                out.writestr("frames.json", json.dumps(dict(mapRevision=self.revision, frames=records)))
            pending.replace(target)
            history = sorted((p for p in target.parent.glob("*.zip") if re.fullmatch(r"\d{20}-[0-9a-f]{24}", p.stem)),
                             reverse=True)
            for old in history[8:]:
                old.unlink(missing_ok=True)
                for ref in old.parent.glob(old.stem + ".*.anchors.npz"):
                    ref.unlink(missing_ok=True)
        except OSError as exc:
            print(f"Walking frame history: {exc}", flush=True)
        finally:
            pending.unlink(missing_ok=True)


def write_walk_references(path, views, revision, focal):
    """Only promote independent map solves that agree across three bearings."""
    from scripts.pilot.world_map_lab.verify_world_scene_candidates import write_tracking_atlas

    best = []
    for _, origin, _ in views:
        cluster = []
        for frame in sorted(views, key=lambda row: row[1]["supports"], reverse=True):
            pose = frame[1]
            if math.dist(pose["eye"], origin["eye"]) > 0.9 or any(
                math.dist(pose["eye"], old[1]["eye"]) > .9 or
                abs(math.remainder(pose["heading"] - old[1]["heading"], math.tau)) < .3 for old in cluster
            ):
                continue
            cluster.append(frame)
        if len(cluster) > len(best):
            best = cluster
    if len(best) < 3:
        return False
    poses = [p for _, p, _ in best]
    return write_tracking_atlas(path, [cv2.cvtColor(im, cv2.COLOR_GRAY2BGR) for im, _, _ in best],
                                [points for _, _, points in best],
                                [dict(frame=i, pose=p) for i, p in enumerate(poses)], poses[0],
                                focal, revision, confirmed=poses)
