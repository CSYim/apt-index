"""Make the voice files the 말문 web app plays (so sound works even in silent mode).

Reads every line the app can speak from ../index.html and ../news.json, synthesizes the
missing ones with the Supertonic 2 ONNX model (English + Korean), and writes
../audio/<key>.mp3 plus ../audio/index.json. Existing files are kept.

Usage:  python3 -I make_audio.py --model /path/to/supertonic-2 [--verify]   (folder with onnx/ and voice_styles/)
Needs:  pip install onnxruntime numpy (and faster-whisper for --verify) ; ffmpeg on PATH.
Verify: each clip is transcribed back; if words are missing it is remade with other settings (best kept).
Key:    'e' or 'k' + the app's own djb2 hash of the exact text (see hash() in index.html).
Lines that carry the child's name ({C}/{K}) are skipped on purpose: the name stays off the public site.
"""
import argparse, json, os, re, subprocess, sys, unicodedata
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.dirname(HERE)
OUT = os.path.join(APP, 'audio')

# Fixed lines spoken by the driving/shadowing player (checked against index.html below).
FIXED_KO = [
    '이번에는 한국어를 듣고, 영어로 먼저 말해 보세요.',
    '수고했어요. 노트 표현을 처음부터 다시 들을게요.',
    '수고했어요. 다음 주제로 넘어갈게요.',
    '이제 한 문장씩 따라 말해 보세요.',
    '마지막으로, 들으면서 동시에 따라 말해 보세요.',
    '수고했어요. 다음 글로 넘어갈게요.',
    '좋아요!', '거의 맞았어요.', '정답을 들어 보세요.',
]
TOPIC_INTRO = '{name}. 표현 {n}개를 배워 볼게요. 들리는 대로 따라 말해 보세요.'
SH_INTRO = '{ko}. 먼저 전체를 들어 보세요.'


def js_hash(s):
    """Same as the app: djb2 over UTF-16 code units, unsigned, base 36."""
    h = 5381
    data = s.encode('utf-16-le')
    for i in range(0, len(data), 2):
        h = (h * 33 + (data[i] | data[i + 1] << 8)) & 0xFFFFFFFF
    digits = '0123456789abcdefghijklmnopqrstuvwxyz'
    out = ''
    while True:
        h, r = divmod(h, 36)
        out = digits[r] + out
        if h == 0:
            return out


def key(lang, text):
    return ('k' if lang == 'ko' else 'e') + js_hash(text)


def block(html, name):
    m = re.search(r'<script type="text/plain" id="%s">(.*?)</script>' % name, html, re.S)
    return m.group(1) if m else ''


def collect():
    html = open(os.path.join(APP, 'index.html'), encoding='utf-8').read()
    for s in FIXED_KO:
        assert s in html, 'player line changed in index.html: ' + s
    assert TOPIC_INTRO.split('{n}')[1] in html and SH_INTRO.split('}')[1] in html
    lines = []  # (lang, text)
    add = lambda lang, t: t and lines.append((lang, t))
    for tr in ('kid', 'adult'):
        name, items = None, []
        def flush():
            if name is not None:
                add('ko', TOPIC_INTRO.format(name=name, n=len(items)))
        for raw in block(html, 'd-' + tr).split('\n'):
            line = raw.strip()
            if not line:
                continue
            if line[0] == '#':
                flush(); name, items = line[1:].strip(), []
                continue
            if line[0] == '>':
                line = line[1:]
            items.append(line)
            if '{C}' in line or '{K}' in line:
                continue
            parts = line.split('|')
            add('en', parts[0].strip()); add('ko', (parts[1] if len(parts) > 1 else '').strip())
        flush()
    for n in range(1, 13):
        add('ko', TOPIC_INTRO.format(name='노트 표현', n=n))
    for raw in block(html, 'd-sh').split('\n'):
        line = raw.strip()
        if not line:
            continue
        if line[0] == '@':
            p = line[1:].split('|')
            add('ko', SH_INTRO.format(ko=p[3]))
            continue
        if '{C}' in line or '{K}' in line:
            continue
        parts = line.split('|')
        add('en', parts[0].strip()); add('ko', (parts[1] if len(parts) > 1 else '').strip())
    news = os.path.join(APP, 'news.json')
    if os.path.exists(news):
        for d in json.load(open(news, encoding='utf-8')).get('days', [])[:14]:
            date = str(d.get('date', ''))
            ko = str(d.get('ko', '')) + ' · %d월 %d일' % (int(date[5:7]), int(date[8:10]))
            add('ko', SH_INTRO.format(ko=ko))
            for x in d.get('items', []):
                add('en', str(x.get('en', ''))); add('ko', str(x.get('ko', '')))
    for s in FIXED_KO:
        add('ko', s)
    seen, out = set(), []
    for lang, t in lines:
        k = key(lang, t)
        if k not in seen:
            seen.add(k); out.append((k, lang, t))
    return out


class Voice:
    def __init__(self, model_dir, style='F2'):
        import onnxruntime as ort
        onnx = os.path.join(model_dir, 'onnx')
        self.cfg = json.load(open(os.path.join(onnx, 'tts.json')))
        self.indexer = json.load(open(os.path.join(onnx, 'unicode_indexer.json')))
        load = lambda n: ort.InferenceSession(os.path.join(onnx, n), providers=['CPUExecutionProvider'])
        self.dp, self.enc = load('duration_predictor.onnx'), load('text_encoder.onnx')
        self.est, self.voc = load('vector_estimator.onnx'), load('vocoder.onnx')
        st = json.load(open(os.path.join(model_dir, 'voice_styles', style + '.json')))
        self.ttl = np.array(st['style_ttl']['data'], dtype=np.float32).reshape(st['style_ttl']['dims'])
        self.sdp = np.array(st['style_dp']['data'], dtype=np.float32).reshape(st['style_dp']['dims'])
        self.sr = self.cfg['ae']['sample_rate']
        self.chunk = self.cfg['ae']['base_chunk_size'] * self.cfg['ttl']['chunk_compress_factor']
        self.ldim = self.cfg['ttl']['latent_dim'] * self.cfg['ttl']['chunk_compress_factor']

    def ids(self, text, lang):
        t = unicodedata.normalize('NFKD', text)
        for a, b in {'–': '-', '—': '-', '“': '"', '”': '"', '‘': "'", '’': "'", '·': ',', '|': ' ', '/': ' '}.items():
            t = t.replace(a, b)
        t = re.sub(r'\s+', ' ', t).strip()
        if not re.search(r'[.!?,;:\'"]$', t):
            t += '.'
        t = '<%s>%s</%s>' % (lang, t, lang)
        ids = np.array([[self.indexer[ord(c)] for c in t]], dtype=np.int64)
        return ids, np.ones((1, 1, ids.shape[1]), dtype=np.float32)

    def say(self, text, lang, speed, steps=8, seed=0):
        ids, mask = self.ids(text, lang)
        dur = self.dp.run(None, {'text_ids': ids, 'style_dp': self.sdp, 'text_mask': mask})[0] / speed
        emb = self.enc.run(None, {'text_ids': ids, 'style_ttl': self.ttl, 'text_mask': mask})[0]
        n = int(dur[0] * self.sr)
        L = (n + self.chunk - 1) // self.chunk
        rng = np.random.default_rng(seed)
        x = rng.standard_normal((1, self.ldim, L)).astype(np.float32)
        lmask = np.ones((1, 1, L), dtype=np.float32)
        tot = np.array([steps], dtype=np.float32)
        for s in range(steps):
            x = self.est.run(None, {'noisy_latent': x, 'text_emb': emb, 'style_ttl': self.ttl, 'text_mask': mask,
                                    'latent_mask': lmask, 'current_step': np.array([s], dtype=np.float32),
                                    'total_step': tot})[0]
        wav = self.voc.run(None, {'latent': x})[0][0, :n]
        return np.clip(wav, -1, 1)


TRIES = [(1.05, 0), (1.1, 1), (1.0, 2), (1.15, 3), (1.05, 4), (1.1, 5)]


def words(t):
    t = t.lower().replace('’', "'")
    return re.sub(r"[^a-z0-9' ]+", ' ', t).replace("'", '').split()


def hangul(t):
    return re.sub(r'[^가-힣0-9]', '', unicodedata.normalize('NFC', t))


class Checker:
    def __init__(self):
        from faster_whisper import WhisperModel
        self.m = {'en': WhisperModel('base.en', device='cpu', compute_type='int8'),
                  'ko': WhisperModel('base', device='cpu', compute_type='int8')}

    def score(self, wav, sr, lang, text):
        import difflib
        pcm = subprocess.run(['ffmpeg', '-loglevel', 'error', '-f', 'f32le', '-ar', str(sr), '-ac', '1', '-i', '-',
                              '-f', 'f32le', '-ar', '16000', '-'], input=wav.astype('<f4').tobytes(),
                             capture_output=True, check=True).stdout
        a = np.frombuffer(pcm, '<f4')
        kw = {'language': 'ko'} if lang == 'ko' else {}
        segs, _ = self.m[lang].transcribe(a, beam_size=1, **kw)
        heard = ''.join(x.text for x in segs)
        if lang == 'ko':
            return difflib.SequenceMatcher(None, hangul(text), hangul(heard)).ratio()
        return difflib.SequenceMatcher(None, words(text), words(heard)).ratio()


def to_mp3(wav, sr, path):
    pcm = (wav * 32767).astype('<i2').tobytes()
    subprocess.run(['ffmpeg', '-loglevel', 'error', '-y', '-f', 's16le', '-ar', str(sr), '-ac', '1', '-i', '-',
                    '-af', 'adelay=200,apad=pad_dur=0.15', '-ar', '24000', '-c:a', 'libmp3lame', '-b:a', '40k', path],
                   input=pcm, check=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--model', required=True)
    ap.add_argument('--limit', type=int, default=0)
    ap.add_argument('--verify', action='store_true')
    a = ap.parse_args()
    os.makedirs(OUT, exist_ok=True)
    todo = collect()
    have = {f[:-4] for f in os.listdir(OUT) if f.endswith('.mp3')}
    need = [x for x in todo if x[0] not in have]
    if a.limit:
        need = need[:a.limit]
    print('lines %d, already %d, to make %d' % (len(todo), len(have & {k for k, _, _ in todo}), len(need)), flush=True)
    if need:
        v = Voice(a.model)
        chk = Checker() if a.verify else None
        exact = 0
        for i, (k, lang, t) in enumerate(need, 1):
            base = int(js_hash(t), 36) % (2 ** 31)
            best, best_sc = None, -1
            for speed, s in (TRIES if chk else TRIES[:1]):
                wav = v.say(t, lang, speed, seed=base + s)
                sc = chk.score(wav, v.sr, lang, t) if chk else 1
                if sc > best_sc:
                    best, best_sc = wav, sc
                if sc >= (0.999 if lang == 'en' else 0.9):
                    break
            exact += best_sc >= (0.999 if lang == 'en' else 0.9)
            if chk and best_sc < (0.999 if lang == 'en' else 0.9):
                print('  best %.2f [%s] %s' % (best_sc, lang, t), flush=True)
            to_mp3(best, v.sr, os.path.join(OUT, k + '.mp3'))
            if i % 50 == 0 or i == len(need):
                print('%d/%d (checked ok %d)' % (i, len(need), exact), flush=True)
    files = sorted(f[:-4] for f in os.listdir(OUT) if f.endswith('.mp3'))
    json.dump({'voice': 'Supertonic 2 F1', 'files': files}, open(os.path.join(OUT, 'index.json'), 'w'), separators=(',', ':'))
    print('index: %d files' % len(files))


if __name__ == '__main__':
    main()
