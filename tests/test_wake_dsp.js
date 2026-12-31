const assert = require('assert');
const { computeFrameMetrics, createDoubleClapDetector } = require('../electron/wake_dsp.js');

function makeSilentFrame(len = 256) {
  return new Uint8Array(len).fill(128);
}

function makeClapFrame(len = 256) {
  // Sharp impulse spike in a few samples -> high peak + high crest factor
  const arr = new Uint8Array(len).fill(128);
  arr[10] = 240; // +0.875
  arr[11] = 20;  // -0.843
  arr[12] = 210;
  return arr;
}

function makeSpeechFrame(len = 256) {
  // Continuous sine wave -> moderate peak, low crest factor (~1.414)
  const arr = new Uint8Array(len);
  for (let i = 0; i < len; i++) {
    arr[i] = Math.round(128 + 38 * Math.sin((i / len) * Math.PI * 16));
  }
  return arr;
}

// 1. Two sharp claps 300ms apart trigger
{
  const det = createDoubleClapDetector();
  const clap = makeClapFrame();
  const quiet = makeSilentFrame();

  assert.strictEqual(det.processFrame(clap, 1000), false);
  assert.strictEqual(det.processFrame(quiet, 1040), false);
  assert.strictEqual(det.processFrame(clap, 1320), false);
  assert.strictEqual(det.processFrame(quiet, 1360), true, 'Double clap 320ms apart should trigger');
}

// 2. Single clap does not trigger
{
  const det = createDoubleClapDetector();
  assert.strictEqual(det.processFrame(makeClapFrame(), 1000), false);
  assert.strictEqual(det.processFrame(makeSilentFrame(), 1040), false);
  assert.strictEqual(det.processFrame(makeSilentFrame(), 2000), false);
}

// 3. Continuous speech (low crest factor / long duration) is rejected
{
  const det = createDoubleClapDetector();
  const speech = makeSpeechFrame();
  for (let t = 1000; t <= 1600; t += 20) {
    assert.strictEqual(det.processFrame(speech, t), false);
  }
}

// 4. Claps too far apart (>650ms) or too close (<150ms) do not trigger
{
  const det = createDoubleClapDetector();
  det.processFrame(makeClapFrame(), 1000);
  det.processFrame(makeSilentFrame(), 1040);
  det.processFrame(makeClapFrame(), 1090); // 90ms gap -> too close
  assert.strictEqual(det.processFrame(makeSilentFrame(), 1120), false);

  det.reset();
  det.processFrame(makeClapFrame(), 2000);
  det.processFrame(makeSilentFrame(), 2040);
  det.processFrame(makeClapFrame(), 2900); // 900ms gap -> too far
  assert.strictEqual(det.processFrame(makeSilentFrame(), 2940), false);
}

// 5. TTS / active-listening gating resets partial clap and blocks trigger
{
  const det = createDoubleClapDetector();
  det.processFrame(makeClapFrame(), 1000);
  det.processFrame(makeSilentFrame(), 1040);
  assert.strictEqual(det.processFrame(makeClapFrame(), 1250, { gated: true }), false);
  assert.strictEqual(det.processFrame(makeSilentFrame(), 1290, { gated: true }), false);
  // Even after ungating, partial first clap was cleared so one clap shouldn't fire
  assert.strictEqual(det.processFrame(makeClapFrame(), 1350, { gated: false }), false);
  assert.strictEqual(det.processFrame(makeSilentFrame(), 1390, { gated: false }), false);
}

const metrics = computeFrameMetrics(makeClapFrame());
assert.ok(metrics.crestFactor > 2.4, 'Clap frame should have high crest factor');
console.log('All double-clap DSP tests passed.');
