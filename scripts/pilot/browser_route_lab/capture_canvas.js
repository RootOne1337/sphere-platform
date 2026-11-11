({selector, seconds, fps, width, height, maxBytes, fullCanvas = false, fitCanvas = false}) => {
  if (window.sphereWorldCapture) throw Error('A capture is already active');
  const source = document.querySelector(selector);
  if (!(source instanceof HTMLCanvasElement) || !source.width || !source.height) {
    throw Error('World canvas is unavailable');
  }
  const sourceWidth = source.width, sourceHeight = source.height;
  if (fullCanvas) {
    width = source.width;
    height = source.height;
    const macroblocks = Math.ceil(width / 16) * Math.ceil(height / 16);
    if (width % 2 || height % 2 || width < 320 || height < 240 || width > 1920 || height > 1080 ||
        macroblocks > 3600 || macroblocks * fps > 108000) {
      throw Error('Full world canvas does not fit the H.264 capture profile');
    }
  }
  const stream = source.captureStream(fps);
  const track = stream.getVideoTracks()[0];
  const reader = new MediaStreamTrackProcessor({track, maxBufferSize: 4}).readable.getReader();
  const canvas = new OffscreenCanvas(width, height);
  const context = canvas.getContext('2d', {alpha: false, willReadFrequently: true});
  const controller = new AbortController();
  const frames = [];
  const chunks = [];
  const pending = new Map();
  const warmupFrames = [];
  let ready = false;
  let armed = false;
  let captureStartedAt;
  let encoderEpoch = null;
  let startupLastTimestamp = null;
  let startupStableFrames = 0;
  let captureDeadline;
  let failure;
  let firstTimestamp = null;
  let lastTimestamp = -1;
  let lastKeyRequest = -1e6;
  let dropped = 0;
  let framingDrops = 0;
  let totalBytes = 0;
  let bufferedBytes = 0;
  const encoder = new VideoEncoder({
    output(chunk) {
      const row = pending.get(chunk.timestamp);
      pending.delete(chunk.timestamp);
      if (!row) return;
      if (firstTimestamp === null) {
        if (chunk.type !== 'key') return;
        firstTimestamp = chunk.timestamp;
        captureStartedAt = row.observedAt;
        clearTimeout(timeout);
        captureDeadline = setTimeout(stop, seconds * 1000);
      }
      const timestampUs = chunk.timestamp - firstTimestamp;
      totalBytes += chunk.byteLength;
      bufferedBytes += chunk.byteLength;
      if (totalBytes > maxBytes || bufferedBytes > 24 * 1024**2) {
        failure = Error('World capture exceeded its video or transfer batch budget');
        stop();
        return;
      }
      const bytes = new Uint8Array(chunk.byteLength);
      chunk.copyTo(bytes);
      chunks.push(bytes);
      frames.push({timestampUs, observedMs: row.observedAt - captureStartedAt,
                   shareUrl: row.shareUrl, bytes: chunk.byteLength, key: chunk.type === 'key'});
    },
    error(error) {
      failure = error;
      controller.abort();
    },
  });
  encoder.configure({codec: 'avc1.42001f', width, height, framerate: fps,
                     bitrate: 4200000, latencyMode: 'realtime', avc: {format: 'annexb'}});
  const stop = () => controller.abort();
  controller.signal.addEventListener('abort', () => { void reader.cancel().catch(() => {}); }, {once: true});
  const timeout = setTimeout(stop, 20000);
  const start = () => {
    if (!ready || armed || controller.signal.aborted) {
      throw Error('World video capture is not ready to start');
    }
    armed = true;
    lastKeyRequest = -1e6;
  };
  const takeVideo = () => {
    if (!chunks.length) return '';
    const blob = new Blob(chunks.splice(0), {type: 'video/h264'});
    bufferedBytes = 0;
    return new Promise((resolve, reject) => {
      const file = new FileReader();
      file.onload = () => resolve(file.result.split(',')[1]);
      file.onerror = () => reject(file.error);
      file.readAsDataURL(blob);
    });
  };
  const promise = (async () => {
    try {
      while (!controller.signal.aborted) {
        const {value, done} = await reader.read();
        if (done) break;
        try {
          encoderEpoch ??= value.timestamp;
          const encoderTimestamp = value.timestamp - encoderEpoch;
          if (encoderTimestamp <= lastTimestamp || encoder.encodeQueueSize >= 5) {
            dropped += 1;
            continue;
          }
          const visible = value.visibleRect;
          if ((fullCanvas || fitCanvas) && (visible.width !== sourceWidth || visible.height !== sourceHeight)) {
            // Keep the original projection and timestamps across transient resize frames.
            framingDrops += 1;
            dropped += 1;
            startupStableFrames = 0;
            if (!armed) ready = false;
            continue;
          }
          if (fitCanvas) {
            const scale = Math.min(width / visible.width, height / visible.height);
            const w = visible.width * scale, h = visible.height * scale;
            context.fillStyle = 'black';
            context.fillRect(0, 0, width, height);
            context.drawImage(value, (width - w) / 2, (height - h) / 2, w, h);
          } else {
            const cropWidth = Math.min(visible.width, visible.height * width / height);
            const cropHeight = Math.min(visible.height, visible.width * height / width);
            context.drawImage(value, (visible.width - cropWidth) / 2, (visible.height - cropHeight) / 2,
                              cropWidth, cropHeight, 0, 0, width, height);
          }
          if (armed && pending.size === 0 && firstTimestamp === null && lastKeyRequest < 0) {
            const pixels = context.getImageData(0, 0, width, height).data;
            let active = 0;
            for (let index = 0; index < pixels.length; index += 68) {
              if (Math.max(pixels[index], pixels[index+1], pixels[index+2]) > 12) active += 1;
            }
            if (active < pixels.length / 680) throw Error('Captured canvas is dark or blank');
          }
          const frame = new VideoFrame(canvas, {timestamp: encoderTimestamp});
          try {
            const keyFrame = armed ? encoderTimestamp - lastKeyRequest >= (firstTimestamp === null ? 250000 : 1e6)
                                   : warmupFrames.length === 0;
            if (armed) pending.set(encoderTimestamp, {observedAt: performance.now(), shareUrl: location.href});
            encoder.encode(frame, {keyFrame});
            if (keyFrame) lastKeyRequest = encoderTimestamp;
          } finally {
            frame.close();
          }
          lastTimestamp = encoderTimestamp;
          if (!armed) {
            const delta = startupLastTimestamp === null ? null : value.timestamp - startupLastTimestamp;
            startupLastTimestamp = value.timestamp;
            warmupFrames.push(delta);
            startupStableFrames = delta > 0 && delta <= 125000 ? startupStableFrames + 1 : 0;
            ready = startupStableFrames >= 24;
          }
        } finally {
          value.close();
        }
      }
      await encoder.flush();
      if (failure) throw failure;
      if (frames.length < 24 || !frames[0]?.key ||
          frames.some((frame, index) => index && frame.timestampUs <= frames[index - 1].timestampUs)) {
        throw Error(`Invalid or too short capture: ${frames.length} frames, ${chunks.length} chunks`);
      }
      return {width, height, fps,
              sourceWidth: fullCanvas || fitCanvas ? sourceWidth : source.width,
              sourceHeight: fullCanvas || fitCanvas ? sourceHeight : source.height,
              ...(fullCanvas || fitCanvas ? {canvasFraming: fullCanvas ? 'full' : 'fit', framingDrops} : {}),
              warmupFrames, frames, dropped};
    } finally {
      clearTimeout(timeout);
      clearTimeout(captureDeadline);
      track.stop();
      if (encoder.state !== 'closed') encoder.close();
    }
  })();
  // Capture failures are read by the caller when the movement script finishes.
  void promise.catch(() => {});
  window.sphereWorldCapture = {promise, stop, start, takeVideo, get ready() { return ready; },
    get startedAt() { return captureStartedAt; },
    status() { return {ready, dropped, warmupFrames, error: failure?.message}; }};
}
