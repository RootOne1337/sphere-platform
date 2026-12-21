"""Prime the local capture track once at startup, before timing a navigation command."""
import time
from Field import scale
from scripts.pilot.world_map_lab.record_native_journey import CAPTURE


def scripts():
    original=CAPTURE.replace('8000000','14000000')
    first,marker,last=original.partition('const rec = new MediaRecorder(stream, options);')
    if not marker or 'warmup.stop()'not in first or 'rec.start('not in last:
        raise ValueError('Changed local capture implementation')
    # Both programs use the same track. No frames from setup are copied to the result.
    prep=first+"""
    if(!stream.active || stream.getVideoTracks().length!==1)throw Error('Missing capture source');
    window.sphereWarmCapture={stream,options};
    return stream.active;
}"""
    capture="""async binding=>{
    const {stream,options}=window.sphereWarmCapture;
    delete window.sphereWarmCapture;
    if(!stream.active || stream.getVideoTracks()[0].readyState!=='live')throw Error('Capture track was lost');
    """+marker+last
    return prep,capture


def prepare(page):
    first,record=scripts()
    before=time.perf_counter()
    if not page.evaluate(first,'unused'):raise ValueError('Failed to prime capture')
    page._sphere_record=record
    return scale(time.perf_counter()-before)
