// Speech-to-text off the main thread, so live captions never freeze the screen or the timers.
// One job at a time: a final (scoring) request always goes first, and only the newest live-caption
// request is kept, so a slow phone never runs two recognitions at once.
// Messages in:  {id, type:'load'} | {id, type:'run', kind:'partial'|'final', pcm: Float32Array (16 kHz mono)}
// Messages out: {type:'progress', file, loaded, total} | {id, type:'ready'|'text'|'skip'|'error', text?, error?}
import { pipeline } from 'https://cdn.jsdelivr.net/npm/@huggingface/transformers@4.3.2';

const MODEL = 'onnx-community/whisper-base.en';
let loading = null, busy = false, partial = null;
const queue = [];

function load() {
  if (!loading) {
    loading = pipeline('automatic-speech-recognition', MODEL, {
      dtype: { encoder_model: 'q8', decoder_model_merged: 'q8' },
      device: 'wasm',
      progress_callback: (x) => {
        if (x && x.status === 'progress' && x.total) postMessage({ type: 'progress', file: x.file, loaded: x.loaded, total: x.total });
      },
    });
    loading.catch(() => { loading = null; });
  }
  return loading;
}

async function pump() {
  if (busy) return;
  let m = queue.shift();
  if (!m && partial) { m = partial; partial = null; }
  if (!m) return;
  busy = true;
  try {
    const asr = await load();
    if (m.type === 'load') postMessage({ id: m.id, type: 'ready' });
    else {
      const r = await asr(m.pcm);
      postMessage({ id: m.id, type: 'text', text: (r && r.text) || '' });
    }
  } catch (err) {
    postMessage({ id: m.id, type: 'error', error: String((err && err.message) || err) });
  }
  busy = false;
  pump();
}

onmessage = (e) => {
  const m = e.data || {};
  if (m.type === 'run' && m.kind === 'partial') {
    if (partial) postMessage({ id: partial.id, type: 'skip' });
    partial = m;
  } else {
    if (m.type === 'run' && partial) { postMessage({ id: partial.id, type: 'skip' }); partial = null; }
    queue.push(m);
  }
  pump();
};
