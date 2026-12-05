// Speech-to-text off the main thread, so live captions never freeze the screen or the timers.
// Messages in:  {id, type:'load'} | {id, type:'run', pcm: Float32Array (16 kHz mono)}
// Messages out: {type:'progress', file, loaded, total} | {id, type:'ready'|'text'|'error', text?, error?}
import { pipeline } from 'https://cdn.jsdelivr.net/npm/@huggingface/transformers@4.3.2';

let loading = null;
function load() {
  if (!loading) {
    loading = pipeline('automatic-speech-recognition', 'onnx-community/whisper-tiny.en', {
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

onmessage = async (e) => {
  const { id, type, pcm } = e.data || {};
  try {
    const asr = await load();
    if (type === 'load') { postMessage({ id, type: 'ready' }); return; }
    const r = await asr(pcm);
    postMessage({ id, type: 'text', text: (r && r.text) || '' });
  } catch (err) {
    postMessage({ id, type: 'error', error: String((err && err.message) || err) });
  }
};
