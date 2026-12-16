"""Intent bench: text-only tests of local intent matching. No Home Assistant access, no actions."""
import asyncio, csv, json, os, re, resource, statistics, subprocess, sys, time
import numpy as np
from aiohttp import web
from rapidfuzz import process, fuzz

DATA = '/data'
HERE = os.path.dirname(__file__)
MODELS = {
    'minilm_en': ('Xenova/all-MiniLM-L6-v2', 'onnx/model_quantized.onnx', ''),
    'e5_small_multi': ('Xenova/multilingual-e5-small', 'onnx/model_quantized.onnx', 'query: '),
}
EX = {
'LIGHT_ON':['turn on the light','lights on','switch on the lamp','turn on the kitchen light','light on please'],
'LIGHT_OFF':['turn off the light','lights off','switch off the lamp','turn off the bedroom lights','light off please'],
'LIGHT_DIM':['dim the lights','make the light dimmer','lights dim','brighter lights','set the light to fifty percent'],
'LIGHT_TIMED':['turn on the light for five minutes','lamp on for ten seconds','light for one minute','switch on the light for two minutes'],
'TIMER_SET':['set a timer for five minutes','timer for ten seconds','start a timer','put a timer on for one minute','another timer for thirty seconds'],
'MUSIC_PLAY':['play some music','put on music','play something relaxing','put on a song by an artist','play the album'],
'MUSIC_RESUME':['resume the music','continue playing','unpause the music','start the music again'],
'MUSIC_PAUSE':['pause the music','stop the music','turn off the music','music off'],
'MUSIC_QUERY':['what is playing','what song is this','which music is playing right now'],
'TV_APP':['open netflix on the tv','start youtube on the television','put the tv on'],
'CLAUDE':['what is the weather','tell me a joke','what is the capital of a country','calculate a number times a number','tell me the news','who is the president'],
'SLEEP':['go to sleep','stop listening','goodnight'],
'NONE':['hmm','okay','never mind','thank you','yes','no'],
}
EXL = [(t, k) for k, v in EX.items() for t in v]
norm = lambda s: re.sub(r'[^a-z0-9 ]', '', s.lower()).strip()
rows = list(csv.DictReader(open(os.path.join(HERE, 'testset.tsv')), delimiter='\t', quoting=csv.QUOTE_NONE))
state = {'models': {}, 'results': {}, 'log': [], 'busy': False}

def log(m):
    state['log'].append(time.strftime('%H:%M:%S ') + m); print(m, flush=True)

def rss_mb():
    return int(open('/proc/self/status').read().split('VmRSS:')[1].split()[0]) // 1024

def cpu_model():
    try:
        t = open('/proc/cpuinfo').read()
        return re.search(r'model name\s*:\s*(.+)', t).group(1), t.count('processor\t')
    except Exception as e:
        return str(e), 0

class Emb:
    def __init__(self, repo, f, prefix):
        import onnxruntime as ort
        from tokenizers import Tokenizer
        from huggingface_hub import hf_hub_download
        t0 = time.time()
        self.prefix = prefix
        self.tok = Tokenizer.from_file(hf_hub_download(repo, 'tokenizer.json', cache_dir=DATA))
        so = ort.SessionOptions(); so.intra_op_num_threads = 2
        self.s = ort.InferenceSession(hf_hub_download(repo, f, cache_dir=DATA), so, providers=['CPUExecutionProvider'])
        self.inputs = {i.name for i in self.s.get_inputs()}
        self.load_s = time.time() - t0
        self.ex = self.embed([t for t, _ in EXL])
    def embed(self, texts):
        enc = [self.tok.encode(self.prefix + t).ids[:64] for t in texts]
        L = max(len(e) for e in enc)
        pad = 1 if 'e5' in self.prefix or self.prefix else 0
        ids = np.array([e + [pad] * (L - len(e)) for e in enc], dtype=np.int64)
        m = np.array([[1] * len(e) + [0] * (L - len(e)) for e in enc], dtype=np.int64)
        feed = {'input_ids': ids, 'attention_mask': m}
        if 'token_type_ids' in self.inputs: feed['token_type_ids'] = np.zeros_like(ids)
        h = self.s.run(None, feed)[0]
        v = (h * m[..., None]).sum(1) / m.sum(1, keepdims=True)
        return v / np.linalg.norm(v, axis=1, keepdims=True)
    def classify(self, q):
        s = (self.embed([q]) @ self.ex.T)[0]; i = int(s.argmax()); return EXL[i][1], float(s[i])

exn = [norm(t) for t, _ in EXL]
def rf(q):
    r = process.extractOne(norm(q), exn, scorer=fuzz.token_set_ratio); return EXL[r[2]][1], r[1] / 100

def evaluate(name, f, reps=1):
    lat, ok, okr, nr, preds = [], 0, 0, 0, []
    for rep in range(reps):
        for rw in rows:
            t0 = time.perf_counter(); p, s = f(rw['text']); lat.append((time.perf_counter() - t0) * 1000)
            if rep == 0:
                hit = p == rw['intent']; ok += hit; preds.append((rw['intent'], p, s, rw['text']))
                if rw['src'] == 'r': nr += 1; okr += hit
    lat.sort()
    sweep = {}
    for th in (0.0, 0.5, 0.6, 0.7, 0.8, 0.9):
        right = sum(1 for g, p, s, _ in preds if s >= th and g == p)
        wrong = sum(1 for g, p, s, _ in preds if s >= th and g != p)
        sweep[str(th)] = {'right': right, 'wrong_acted': wrong, 'sent_on': len(preds) - right - wrong}
    # safety-critical: a light/timer/music command misread as another action
    return {'n': len(rows), 'acc': round(ok / len(rows), 3), 'acc_real': f'{okr}/{nr}',
            'lat_ms_median': round(statistics.median(lat), 3), 'lat_ms_p95': round(lat[int(.95 * len(lat))], 3),
            'lat_ms_max': round(lat[-1], 3), 'reps': reps, 'sweep': sweep, 'rss_mb': rss_mb(),
            'misses': [[g, p, round(s, 2), t] for g, p, s, t in preds if g != p]}

def run_all(reps):
    state['busy'] = True
    try:
        cm, cores = cpu_model()
        res = {'cpu': cm, 'cores': cores, 'started': time.strftime('%Y-%m-%d %H:%M:%S'), 'rss_before_mb': rss_mb(), 'methods': {}}
        res['methods']['rapidfuzz_token_set'] = evaluate('rf', rf, reps)
        for k, (repo, f, pre) in MODELS.items():
            try:
                if k not in state['models']:
                    log('loading ' + k); state['models'][k] = Emb(repo, f, pre)
                m = state['models'][k]
                r = evaluate(k, m.classify, reps); r['load_s'] = round(m.load_s, 1); res['methods'][k] = r
                log(f'{k}: acc {r["acc"]} median {r["lat_ms_median"]} ms')
            except Exception as e:
                res['methods'][k] = {'error': repr(e)}; log(f'{k} failed: {e!r} {dir(m.tok)[:0] if False else ""}')
        if os.environ.get('RUN_LLM') == 'true':
            res['methods']['llm'] = {'note': 'LLM stage not enabled in 0.1.0'}
        res['rss_after_mb'] = rss_mb()
        state['results'][time.strftime('%H%M%S')] = res; state['last'] = res
        json.dump(state['results'], open(DATA + '/results.json', 'w'))
    finally:
        state['busy'] = False

async def h_run(req):
    if state['busy']: return web.json_response({'busy': True})
    reps = int(req.query.get('reps', '1'))
    asyncio.get_event_loop().run_in_executor(None, run_all, reps)
    return web.json_response({'started': True, 'reps': reps})
async def h_state(req):
    return web.json_response({'busy': state['busy'], 'log': state['log'][-30:], 'last': state.get('last'), 'rss_mb': rss_mb()})
async def h_classify(req):
    q = req.query.get('q', ''); out = {'rapidfuzz': rf(q)}
    for k, m in state['models'].items(): out[k] = m.classify(q)
    return web.json_response(out)
async def h_index(req):
    return web.Response(text='Intent bench: GET api/run?reps=N, api/state, api/classify?q=...  Text only; changes nothing.')

app = web.Application()
app.add_routes([web.get('/', h_index), web.get('/api/run', h_run), web.get('/api/state', h_state), web.get('/api/classify', h_classify)])
if __name__ == '__main__':
    web.run_app(app, host='0.0.0.0', port=8099)
