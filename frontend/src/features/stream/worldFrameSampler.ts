export type WorldFrameMetrics = {
  sourceWidth: number;
  sourceHeight: number;
  width: number;
  height: number;
  jpegBytes: number;
  encodeMs: number;
  clock: "capture" | "receive" | "presentation";
};

type Frame = Omit<WorldFrameMetrics, "jpegBytes" | "encodeMs"> & {
  seq: number;
  mediaTime: number;
  captured: number;
  encodingStarted: number;
  blob: Promise<Blob>;
};

export function worldFrameMetrics(frame: Frame, jpeg: Blob): WorldFrameMetrics {
  const { sourceWidth, sourceHeight, width, height, clock, encodingStarted } = frame;
  return { sourceWidth, sourceHeight, width, height, clock, jpegBytes: jpeg.size,
    encodeMs: Math.round(performance.now() - encodingStarted) };
}

export function worldFrameSampler(video: HTMLVideoElement) {
  const canvas = document.createElement("canvas");
  const ctx = canvas.getContext("2d", { alpha: false });
  if (!ctx || typeof video.requestVideoFrameCallback !== "function")
    throw Error("video_unsupported");
  let previousFrames = -1;
  let previousMediaTime = -1;
  return (signal: AbortSignal, lastSequence: number, detailed = false, maxAge = 320) => {
    if (signal.aborted) throw Error("stream_stopped");
    return new Promise<Frame | null>((resolve, reject) => {
      let id: number;
      const cleanup = () => {
        clearTimeout(timeout);
        signal.removeEventListener("abort", cancelled);
      };
      const cancelled = () => {
        video.cancelVideoFrameCallback(id);
        cleanup();
        reject(Error("stream_stopped"));
      };
      const timeout = setTimeout(() => {
        video.cancelVideoFrameCallback(id);
        cleanup();
        resolve(null);
      }, 1500);
      const sample: VideoFrameRequestCallback = (now, meta) => {
        const { videoWidth: sourceWidth, videoHeight: sourceHeight } = video;
        if (signal.aborted || document.hidden || video.paused ||
            !sourceWidth || !sourceHeight || Math.abs(sourceWidth / sourceHeight - 16 / 9) > 0.012 ||
            !Number.isFinite(meta.presentationTime) || !Number.isFinite(meta.mediaTime) || meta.mediaTime < 0 ||
            !Number.isSafeInteger(meta.presentedFrames) || meta.presentedFrames < 0) {
          cleanup();
          reject(Error("stream_geometry_or_clock"));
          return;
        }
        const timing = meta as VideoFrameCallbackMetadata & { captureTime?: number; receiveTime?: number };
        const captureValid = typeof timing.captureTime === "number" && Number.isFinite(timing.captureTime)
          && timing.captureTime >= 0 && timing.captureTime <= now;
        const receiveValid = typeof timing.receiveTime === "number" && Number.isFinite(timing.receiveTime)
          && timing.receiveTime >= 0 && timing.receiveTime <= now;
        const timestamp = captureValid ? timing.captureTime : receiveValid ? timing.receiveTime : undefined;
        const captured = Math.min(now, meta.presentationTime, timestamp ?? now);
        if ((meta.presentedFrames === previousFrames && meta.mediaTime === previousMediaTime) ||
            performance.now() - captured >= maxAge) {
          id = video.requestVideoFrameCallback(sample);
          return;
        }
        previousFrames = meta.presentedFrames;
        previousMediaTime = meta.mediaTime;
        cleanup();
        try {
          const width = detailed && sourceWidth >= 1280 ? (sourceWidth >= 1920 ? 1920 : 1280) : 640;
          const height = width * 9 / 16;
          if (canvas.width !== width || canvas.height !== height) {
            canvas.width = width;
            canvas.height = height;
          }
          const encodingStarted = performance.now();
          ctx.imageSmoothingQuality = "high";
          ctx.drawImage(video, 0, 0, width, height);
          const blob = new Promise<Blob>((accept, fail) => {
            canvas.toBlob(b => b ? accept(b) : fail(Error("frame_encode")), "image/jpeg", detailed ? .96 : .95);
          });
          // The browser's counter can restart on a new media track. Keep the
          // request sequence monotonic and pass the real media timestamp separately.
          resolve({
            seq: Math.max(lastSequence + 1, meta.presentedFrames),
            mediaTime: meta.mediaTime,
            captured, sourceWidth, sourceHeight, width, height, encodingStarted, blob,
            clock: captureValid ? "capture" : receiveValid ? "receive" : "presentation",
          });
        } catch (error) {
          reject(error);
        }
      };
      id = video.requestVideoFrameCallback(sample);
      signal.addEventListener("abort", cancelled, { once: true });
    });
  };
}
