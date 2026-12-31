/**
 * J.A.R.V.I.S. Acoustic Wake DSP
 * Pure functions for frame metrics and double-clap transient detection.
 * Works in both Electron renderer (window.JarvisWakeDSP) and Node tests (module.exports).
 */
(function (root, factory) {
  if (typeof module === 'object' && module.exports) {
    module.exports = factory();
  } else {
    root.JarvisWakeDSP = factory();
  }
}(typeof self !== 'undefined' ? self : this, function () {

  function computeFrameMetrics(byteTimeDomainData) {
    if (!byteTimeDomainData || byteTimeDomainData.length === 0) {
      return { peak: 0, rms: 0, crestFactor: 0 };
    }
    let sumSq = 0;
    let peak = 0;
    for (let i = 0; i < byteTimeDomainData.length; i++) {
      const sample = (byteTimeDomainData[i] - 128) / 128;
      const absVal = Math.abs(sample);
      if (absVal > peak) peak = absVal;
      sumSq += sample * sample;
    }
    const rms = Math.sqrt(sumSq / byteTimeDomainData.length);
    const crestFactor = rms > 0.001 ? peak / rms : 0;
    return { peak, rms, crestFactor };
  }

  function createDoubleClapDetector(options = {}) {
    const minGapMs = options.minGapMs ?? 150;
    const maxGapMs = options.maxGapMs ?? 650;
    const minPeak = options.minPeak ?? 0.22;
    const minCrestFactor = options.minCrestFactor ?? 2.4;
    const maxClapDurationMs = options.maxClapDurationMs ?? 160;
    const cooldownMs = options.cooldownMs ?? 1500;

    let noiseFloor = 0.02;
    let inPulse = false;
    let pulseStartMs = 0;
    let pulseValid = false;
    let lastClapMs = 0;
    let cooldownUntil = 0;

    function reset() {
      inPulse = false;
      pulseStartMs = 0;
      pulseValid = false;
      lastClapMs = 0;
    }

    function processFrame(byteTimeDomainData, nowMs = Date.now(), state = {}) {
      if (state.gated || nowMs < cooldownUntil) {
        if (state.gated) reset();
        return false;
      }

      const { peak, rms, crestFactor } = computeFrameMetrics(byteTimeDomainData);

      // Slowly adapt ambient noise floor during non-impulsive background
      if (!inPulse && peak < minPeak * 0.7) {
        noiseFloor = noiseFloor * 0.92 + rms * 0.08;
      }

      const dynamicPeakGate = Math.max(minPeak, noiseFloor * 3.5);

      if (!inPulse) {
        if (peak >= dynamicPeakGate && crestFactor >= minCrestFactor) {
          inPulse = true;
          pulseStartMs = nowMs;
          pulseValid = true;
        }
        return false;
      }

      // Inside an active pulse: invalidate if sustained like speech/music
      if (nowMs - pulseStartMs > maxClapDurationMs) {
        pulseValid = false;
      }

      // Pulse ended when amplitude decays below release threshold
      if (peak < minPeak * 0.55) {
        const wasValid = pulseValid;
        const clapTime = pulseStartMs;
        inPulse = false;
        pulseValid = false;

        if (!wasValid) {
          return false;
        }

        if (lastClapMs > 0) {
          const gap = clapTime - lastClapMs;
          if (gap >= minGapMs && gap <= maxGapMs) {
            reset();
            cooldownUntil = nowMs + cooldownMs;
            return true;
          }
        }
        lastClapMs = clapTime;
      }

      return false;
    }

    return {
      processFrame,
      reset,
    };
  }

  return {
    computeFrameMetrics,
    createDoubleClapDetector,
  };
}));
