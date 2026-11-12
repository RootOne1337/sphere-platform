"""Compare stationary camera offsets at a live localization loss, without driving."""

import base64
import hashlib
import math

from scripts.pilot.atomic_json import write_json
from scripts.pilot.browser_route_lab.follow_world import render_camera_for_frame

_SAMPLE = r"""async ({after, dx, dy, frameAt, baseline}) => {
    const state = window.__world.state(0);
    const pad = sphereFaggioAnalogStatus();
    const keys = sphereFlightLease.poll().held;
    const age = performance.now() - frameAt;
    const car = state.car;
    const canvas = document.querySelector('canvas');
    const body = {at: state.at, id: car?.id, kmh: car?.kmh, heading: car?.heading,
                  move: car?.move, health: car?.health};
    if (state.mode !== 'drive' || !car || body.kmh !== 0 || body.health !== 1000 ||
        !Array.isArray(body.at) || body.at.length < 2 || !body.at.slice(0, 2).every(Number.isFinite) ||
        !Number.isFinite(body.heading) || !Array.isArray(body.move) || body.move.length !== 3 ||
        !body.move.every(Number.isFinite) || Math.hypot(...body.move) > .01 ||
        (baseline && (body.id !== baseline.id ||
         Math.hypot(body.at[0] - baseline.at[0], body.at[1] - baseline.at[1]) >= .05 ||
         Math.abs(Math.atan2(Math.sin(body.heading - baseline.heading),
                             Math.cos(body.heading - baseline.heading))) >= .001)) ||
        !canvas || document.pointerLockElement !== canvas || keys.length ||
        pad.latchedSteeringAxis !== 0 || pad.latchedPedalDemand !== 0 || pad.smoothedPedalState !== 0)
        return {aborted: 'stationary_neutral_state_unconfirmed', body, pad, keys};
    if (dx || dy) {
        if (!Number.isFinite(age) || age < 0 || age >= 250)
            return {aborted: 'source_age', body, pad, age};
        document.dispatchEvent(new MouseEvent('mousemove', {movementX:dx, movementY:dy, bubbles:true}));
        return {body, sentAt:performance.now()};
    }
    return {body, frame:await sphereLiveObserver.jpeg(after, false)};
}"""


def _angles(render):
    x, y, z, w = render['quaternion']
    return (math.degrees(math.atan2(-2 * (x * z + w * y), 1 - 2 * (x * x + y * y))),
            math.degrees(math.asin(max(-1., min(1., 2 * (w * x - y * z))))))


def capture_stationary_camera_probe(page, output, *, sequence, observed_at):
    """Archive receiver JPEGs and independent diagnostics. Always ends the drive."""
    folder = output / 'camera-probe'
    folder.mkdir()
    report = dict(schema='sphere-stationary-camera-probe-v1', triggerSequence=sequence,
                  endsDrive=True, frames=[], events=[], status='running')
    receipt = folder / 'capture.json'
    stages = (('forward', 0, 0), ('pitch_up', 0, 20), ('pitch_down', 0, -40), ('pitch_return', 0, 20),
              ('yaw_left', -24, 0), ('yaw_right', 48, 0), ('yaw_return', -24, 0))
    baseline = origin = angles = None
    try:
        for stage, dx, dy in stages:
            sent_at = None
            if dx or dy:
                event = page.evaluate(_SAMPLE, dict(after=sequence, dx=dx, dy=dy,
                                                    frameAt=observed_at, baseline=baseline))
                report['events'].append(dict(stage=stage, dx=dx, dy=dy, **event))
                if 'aborted' in event:
                    report['status'] = event['aborted']
                    return report['status']
                sent_at = event['sentAt']
                page.wait_for_timeout(320)
            for _ in range(3):
                page.wait_for_function('seq => sphereLiveObserver.status().sequence > seq',
                                       arg=sequence, timeout=2500)
                sample = page.evaluate(_SAMPLE, dict(after=sequence, dx=0, dy=0,
                                                     frameAt=observed_at, baseline=baseline))
                if 'aborted' in sample:
                    report.update(status=sample['aborted'], rejectedSample=sample)
                    return report['status']
                frame = sample.get('frame')
                render = render_camera_for_frame(
                    frame.get('renderCameraForFrame'), sequence=frame['sequence'],
                    timestamp_us=frame['frameTimestampUs'], browser_ms=frame['observedAtMs'],
                ) if frame else None
                render_age = frame['observedAtMs'] - render['renderAtMs'] if render is not None else math.inf
                if (frame is None or not 0 <= render_age <= 50 or not 0 <= frame['ageMs'] < 250 or
                        sent_at is not None and render['renderAtMs'] <= sent_at):
                    report['status'] = 'fresh_post_event_render_unconfirmed'
                    return report['status']
                baseline = baseline or sample['body']
                observed_at, sequence = frame['observedAtMs'], frame['sequence']
                origin = observed_at if origin is None else origin
                yaw, pitch = _angles(render)
                angles = angles or (yaw, pitch)
                image = base64.b64decode(frame['jpeg'], validate=True)
                if not 100 <= len(image) <= 384 * 1024:
                    raise ValueError('Camera probe JPEG outside live observation bounds')
                name = f'{sequence:06}-{stage}.jpg'
                (folder / name).write_bytes(image)
                report['frames'].append(dict(stage=stage, sequence=sequence, file=name,
                                             jpegSha256=hashlib.sha256(image).hexdigest(),
                                             captureMs=observed_at - origin, browserAgeMs=frame['ageMs'],
                                             sourceBrowserMs=observed_at, frameTimestampUs=frame['frameTimestampUs'],
                                             renderAgeMs=render_age,
                                             render=render, body=sample['body'],
                                             yawDeltaDeg=(yaw - angles[0] + 180.) % 360. - 180.,
                                             pitchDeltaDeg=pitch - angles[1]))
        report['status'] = 'captured'
        return report['status']
    except Exception as error:
        report.update(status='capture_error', error=str(error))
        raise
    finally:
        write_json(receipt, report)
