"""Retrieval engines (Sprint 8): one entry point for the three owner-approved, frozen engines.

  mode       engine id       code (imported read-only from P01/frozen, never copied or edited)
  lexical    E_LEXICAL_V1    frozen/E_LEXICAL_V1/code   basira_exp (strategy D + E4 references + fill)   CORE DEFAULT
  semantic   E_SEMANTIC_V1   frozen/E_SEMANTIC_V1/code  basira_sem (multilingual-e5-small @614241f6, C1, exact)
  hybrid     E_HYBRID_V1     frozen/E_HYBRID_V1/code    basira_hybrid (HY9: WRRF k=60, 0.6/0.4, 50/50, R2, Q2)

What this module adds is wiring only: which engine runs, when heavy resources load, and what happens when they are
missing. Ranking always comes from the frozen code:
  * lexical  : frozen LexicalAdapter.candidates() (the frozen engine's full ordered pool) -> frozen
               engine._lexical_only() order -> frozen evidence.finalize();
  * semantic : frozen SemanticIndex.encode_query() + rank() (material-type filter applied before top-k, as in the
               frozen engine) -> frozen evidence.finalize();
  * hybrid   : frozen HybridEngine.search() end to end (evidence.finalize() included), lexical_fallback=False.
evidence.finalize() is the one shared evidence stage: row exists, enabled, E0 is_intact (text + content hash),
optional material-type filter, 36,000-character budget, top_k.

Resource rules
  * Nothing heavy is imported or loaded at start-up. A lexical-only process never imports torch, transformers or
    numpy-based index code and never reads the model or the index (tested).
  * The embedding model loads on the first semantic or hybrid call and is kept for the life of the process (one copy
    per process, shared by every Engine instance). The
    vector index loads with it and is kept while the active release keeps the same content fingerprint.
  * Before torch is imported in this process, a child process imports it first (TB-06 guard). If the child dies with
    the oneMKL loader error it is retried once; if it still fails the engine reports `semantic_runtime_unavailable`
    instead of the server process being killed by the native loader.
  * There is no fallback between engines. A semantic or hybrid request that cannot be served raises
    EngineUnavailable with a specific reason; it is never answered by another engine.

Index selection
  An index is used only if its manifest is complete, its model id + revision and chunking config are the approved
  E_SEMANTIC_V1 ones, its knowledge fingerprint equals the fingerprint of the ACTIVE release, and its files match the
  sizes and sha256 recorded in the manifest. Anything else is refused with a reason:
  semantic_index_unavailable (no approved-config index at all), semantic_index_incompatible (only indexes built for
  other content), semantic_index_corrupt (files differ from the manifest).
"""
import hashlib
import importlib.util
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

from .errors import BasiraError

MODES = ('lexical', 'semantic', 'hybrid')
ROOT = Path(__file__).resolve().parents[3]
profile_path = ROOT / '.basira-profile'
PROFILE = os.environ.get('BASIRA_PROFILE') or (profile_path.read_text(encoding='ascii').strip() if profile_path.exists() else 'core')
if PROFILE not in ('core', 'full'):
    raise ValueError("Use core or full for BASIRA_PROFILE")
DEFAULT_MODE = 'hybrid' if PROFILE == 'full' else 'lexical'
os.environ.setdefault('HF_HOME', str(ROOT / 'hf_home'))
os.environ.setdefault('HF_HUB_OFFLINE', '1')
os.environ.setdefault('BASIRA_INDEX_ROOTS', str(ROOT / 'sprint5' / 'semantic_indexes'))
if sys.platform == 'win32':
    sys.path.append(str(Path(__file__).resolve().parent.parent / 'windows'))
ENGINE_IDS = {'lexical': 'E_LEXICAL_V1', 'semantic': 'E_SEMANTIC_V1', 'hybrid': 'E_HYBRID_V1'}
from .filtered import ENGINE_IDS_V2, SEMANTIC_ID_V2  # noqa: E402  S8.1 / Sprint 8 closeout (see docs/ENGINE_VERSIONS.md)
FILTER_STAGE = {'v2': 'candidate_generation', 'semantic': 'candidate_generation'}
EVIDENCE_BUDGET = 36000
SEMANTIC_DEPTH = 100          # documents ranked before the evidence stage (top_k <= 20 after budget / validation)

P01 = Path(os.environ.get('BASIRA_P01') or Path(__file__).resolve().parents[3])
FROZEN = P01 / 'frozen'
FROZEN_CODE = {'lexical': FROZEN / 'E_LEXICAL_V1' / 'code', 'semantic': FROZEN / 'E_SEMANTIC_V1' / 'code',
               'hybrid': FROZEN / 'E_HYBRID_V1' / 'code'}
APPROVED_HY9 = {'lexical': 'D', 'fusion': 'wrrf', 'k': 60, 'wL': 0.6, 'wS': 0.4, 'depth_L': 50, 'depth_S': 50,
                'reference': 'R2', 'routing': 'Q2', 'abstain': None}
APPROVED_LEXICAL = {'strategy': 'D', 'reference': 'e4', 'reference_fill': True}
APPROVED_MODEL_KEY = 'S1'
APPROVED_CHUNKING_ID = 'C1-tok256-o32-v1'
ONEMKL_ERROR = 'oneMKL FATAL ERROR'


class EngineUnavailable(BasiraError):
    """A requested engine cannot serve. `reason` is stable and machine-readable; nothing else is tried instead."""
    code = 'engine_unavailable'
    RETRYABLE = {'semantic_runtime_unavailable'}

    def __init__(self, mode, reason, detail):
        super().__init__(detail)
        self.mode, self.reason = mode, reason
        self.retryable = reason in self.RETRYABLE


# ------------------------------------------------------------------------------------------- frozen code loading
_frozen_ready = False


def _frozen_paths():
    """Put the frozen packages on sys.path (read-only, no bytecode). Our own `basira` package is already imported, so
    the frozen lexical engine's `from basira import knowledge` resolves to this package's knowledge.py / search.py,
    which are byte-identical to the E0 dependencies recorded in E_LEXICAL_V1_config.json (tested)."""
    global _frozen_ready
    if _frozen_ready:
        return
    sys.dont_write_bytecode = True
    missing = [str(p) for p in FROZEN_CODE.values() if not p.is_dir()]
    if missing:
        raise BasiraError(f'frozen engine code not found: {missing} (set BASIRA_P01 to the P01 folder)')
    os.environ.setdefault('BASIRA_P01', str(P01))
    for p in (FROZEN_CODE['hybrid'], FROZEN_CODE['semantic'], FROZEN_CODE['lexical']):
        if str(p) not in sys.path:
            sys.path.append(str(p))
    _frozen_ready = True


def frozen_modules():
    """Import the frozen hybrid package (which imports the frozen lexical engine). No torch, no numpy model code."""
    _frozen_paths()
    from basira_hybrid import engine as hy_engine, evidence, adapters
    if hy_engine.HY9 != APPROVED_HY9:
        raise BasiraError(f'frozen E_HYBRID_V1 constant differs from the approved configuration: {hy_engine.HY9}')
    if adapters.LEXICAL_V1_CONFIG != APPROVED_LEXICAL:
        raise BasiraError('frozen E_LEXICAL_V1 adapter configuration differs from the approved one')
    return hy_engine, evidence, adapters


# ------------------------------------------------------------------------------------------- model / index checks
def hf_hub_cache():
    if os.environ.get('HF_HUB_CACHE'):
        return Path(os.environ['HF_HUB_CACHE'])
    return Path(os.environ.get('HF_HOME') or Path.home() / '.cache' / 'huggingface') / 'hub'


def model_fingerprints():
    p = FROZEN / 'E_SEMANTIC_V1' / 'model' / 'model_fingerprints.json'
    return json.loads(p.read_text(encoding='utf-8'))['model_registry_entry']


def model_snapshot_dir():
    m = model_fingerprints()
    return hf_hub_cache() / ('models--' + m['model_id'].replace('/', '--')) / 'snapshots' / m['revision']


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for block in iter(lambda: f.read(1 << 20), b''):
            h.update(block)
    return h.hexdigest()


def check_model_files(full_hash=True):
    """Return [] if every pinned snapshot file is present with the recorded size (and sha256), else the problems."""
    snap, problems = model_snapshot_dir(), []
    for name, rec in model_fingerprints()['snapshot_files'].items():
        p = snap / name
        if not p.is_file():
            problems.append(f'missing {name}')
        elif p.stat().st_size != rec['bytes']:
            problems.append(f'size differs: {name}')
        elif full_hash and sha256_file(p) != rec['sha256']:
            problems.append(f'sha256 differs: {name}')
    return problems


def dependencies_missing():
    return [m for m in ('numpy', 'torch', 'transformers') if importlib.util.find_spec(m) is None]


def index_roots(data_dir, extra=()):
    roots = [Path(data_dir) / 'semantic_indexes']
    roots += [Path(p) for p in extra or ()]
    roots += [Path(p) for p in os.environ.get('BASIRA_INDEX_ROOTS', '').split(os.pathsep) if p]
    return list(dict.fromkeys(roots))


def approved_index_manifests(roots):
    """Every complete index in `roots` built with the approved model, revision and chunking (any knowledge)."""
    m = model_fingerprints()
    out = []
    for root in roots:
        if not root.is_dir():
            continue
        for d in sorted(root.iterdir()):
            mp = d / 'index_manifest.json'
            if not mp.is_file():
                continue
            try:
                man = json.loads(mp.read_text(encoding='utf-8'))
            except ValueError:
                continue
            if man.get('status') != 'complete':
                continue
            if (man.get('model', {}).get('model_id'), man.get('model', {}).get('revision'),
                    man.get('chunking', {}).get('chunking_config_id')) != (m['model_id'], m['revision'],
                                                                           APPROVED_CHUNKING_ID):
                continue
            out.append((d, man))
    return out


def select_index(roots, fingerprint, verify_files=True):
    """(index_dir, manifest) for the active content, or EngineUnavailable with the precise reason."""
    cands = approved_index_manifests(roots)
    if not cands:
        raise EngineUnavailable('semantic', 'semantic_index_unavailable',
                                'No complete E_SEMANTIC_V1 index (multilingual-e5-small @614241f6, C1) in '
                                f'{[str(r) for r in roots]}. Build one: launch.py index build')
    ok = [(d, m) for d, m in cands if m['knowledge_fingerprint']['sha256'] == fingerprint]
    if not ok:
        have = sorted({m['knowledge_fingerprint']['sha256'][:12] for _, m in cands})
        raise EngineUnavailable('semantic', 'semantic_index_incompatible',
                                f'The active knowledge release has content fingerprint {fingerprint[:12]}…; the '
                                f'available index(es) were built for {have}. An index is never used with other '
                                'content. Run: launch.py index update')
    d, man = sorted(ok, key=lambda x: x[1]['index_id'])[0]
    if verify_files:
        for name, rec in (man.get('files') or {}).items():
            p = d / name
            if not p.is_file() or p.stat().st_size != rec['bytes'] or sha256_file(p) != rec['sha256']:
                raise EngineUnavailable('semantic', 'semantic_index_corrupt',
                                        f'index {man["index_id"]}: {name} is missing or differs from its manifest. '
                                        'Rebuild or restore the index.')
    return d, man


PREFLIGHT_DELAYS = (0, 2, 5)    # seconds before each attempt (TB-06 failures observed in short bursts)


def preflight_torch(delays=PREFLIGHT_DELAYS):
    """TB-06 guard: import torch in a child process first, so a native loader abort kills the child, not the server.
    Retried only for the oneMKL loader error, with a short back-off. Returns the record of the attempts."""
    record, out = [], ''
    for i, delay in enumerate(delays):
        time.sleep(delay)
        t = time.perf_counter()
        p = subprocess.run([sys.executable, '-I', '-B', '-c', 'import torch'], capture_output=True, text=True,
                           timeout=300, stdin=subprocess.DEVNULL)
        out = p.stdout + p.stderr
        record.append({'attempt': i + 1, 'returncode': p.returncode, 'seconds': round(time.perf_counter() - t, 2),
                       'onemkl_fatal': ONEMKL_ERROR in out})
        if p.returncode == 0:
            return record
        if ONEMKL_ERROR not in out:
            break
    raise EngineUnavailable('semantic', 'semantic_runtime_unavailable',
                            'torch could not be imported in a child process '
                            f'(attempts: {record}; last error: {out.strip()[-300:]}). Retry later; see TB-06.')


# ------------------------------------------------------------------------------------------- engine set
_ENCODER = {'encoder': None, 'lock': threading.Lock(), 'loads': 0}    # one embedding model per process


class _SemanticAdapter:
    """Frozen SemanticAdapter behaviour with an explicit index directory and a shared encoder (the frozen class reads
    its index location from a module constant). encode() and rank() are the frozen methods themselves."""

    def __init__(self, db_path, index_dir, encoder):
        from basira_hybrid.adapters import SemanticAdapter
        from basira_sem import kb
        from basira_sem.index import SemanticIndex
        self.con = kb.open_ro(str(db_path))
        self.encoder = encoder
        t0 = time.perf_counter()
        self.index = SemanticIndex(index_dir, self.con, encoder, verify='fast')
        self.cold_start = {'index_load_s': time.perf_counter() - t0}
        self.index_id = self.index.manifest['index_id']
        self.encode = SemanticAdapter.encode.__get__(self)
        self.rank = SemanticAdapter.rank.__get__(self)

    def close(self):
        self.con.close()


class EngineSet:
    """Per-process engine holder. Thread-safe: one lock serialises retrieval and loading (the frozen engines are
    sequential and keep per-call state)."""

    def __init__(self, data_dir, extra_index_roots=(), preflight=True):
        self.data_dir = Path(data_dir)
        self.roots = index_roots(self.data_dir, extra_index_roots)
        self.preflight = preflight
        self.lock = threading.RLock()
        self.release_id = None
        self.db_path = None
        self._lexical = None
        self._semantic = None
        self._hybrid = None
        self._lexical_v2 = None       # S8.1: filter applied during candidate generation (only used with a filter)
        self._hybrid_v2 = None
        self._encoder = None
        self._fingerprints = {}
        self.events = []          # load / unload / refusal log (no query text)
        self.torch_preflight = None

    # -------------------------------------------------------------- lifecycle
    def _event(self, **e):
        self.events.append(dict(e, utc=time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())))
        del self.events[:-200]

    def pin(self, release_id, db_path):
        """Bind to the active release. On a release change every release-bound object is dropped; the model is kept."""
        if release_id == self.release_id:
            return
        for name in ('_lexical', '_hybrid', '_lexical_v2', '_hybrid_v2', '_semantic'):
            obj = getattr(self, name)
            if obj is not None:
                con = getattr(obj, 'db', None) or getattr(getattr(obj, 'lexical', None), 'db', None)
                if con is not None:
                    con.close()
                if name == '_semantic':
                    obj.close()
                setattr(self, name, None)
        if self.release_id is not None:
            self._event(kind='release_changed', from_release=self.release_id, to_release=release_id)
        self.release_id, self.db_path = release_id, str(db_path)

    def fingerprint(self):
        if self.release_id not in self._fingerprints:
            _frozen_paths()
            from basira_sem import kb
            con = kb.open_ro(self.db_path)
            try:
                self._fingerprints[self.release_id] = kb.knowledge_fingerprint(con)['sha256']
            finally:
                con.close()
        return self._fingerprints[self.release_id]

    def lexical(self):
        if self._lexical is None:
            _, _, adapters = frozen_modules()
            self._lexical = adapters.LexicalAdapter(self.db_path, 'D')
            self._event(kind='loaded', engine='lexical', release_id=self.release_id)
        return self._lexical

    def lexical_v2(self):
        """E_LEXICAL_V2: frozen LexicalAdapter whose engine is the filter-aware subclass (basira/filtered.py)."""
        if self._lexical_v2 is None:
            _, _, adapters = frozen_modules()
            from .filtered import filtered_engine_class
            ad = adapters.LexicalAdapter(self.db_path, 'D')
            ad.engine.db.close()
            ad.engine = filtered_engine_class()(self.db_path, adapters.LEXICAL_V1_CONFIG)
            ad.cfg, ad.db = ad.engine.cfg, ad.engine.db
            self._lexical_v2 = ad
            self._event(kind='loaded', engine='lexical_v2', release_id=self.release_id)
        return self._lexical_v2

    def hybrid_v2(self):
        """E_HYBRID_V2: frozen HybridEngine + HY9 with the V2 lexical adapter and a type-masked semantic side."""
        if self._hybrid_v2 is None:
            sem = self.semantic('hybrid')
            hy_engine, _, _ = frozen_modules()
            from .filtered import TypedSemantic
            h = hy_engine.HybridEngine(self.db_path, cfg=hy_engine.HY9, semantic=TypedSemantic(sem),
                                       lexical_fallback=False)
            h.lexical.db.close()
            h.lexical = self.lexical_v2()
            h.con = h.lexical.db
            self._hybrid_v2 = h
            self._event(kind='loaded', engine='hybrid_v2', release_id=self.release_id)
        return self._hybrid_v2

    def _load_encoder(self, mode):
        if self._encoder is not None:
            return self._encoder
        with _ENCODER['lock']:
            if _ENCODER['encoder'] is None:
                _ENCODER['encoder'] = self._new_encoder(mode)
                _ENCODER['loads'] += 1
            self._encoder = _ENCODER['encoder']
        return self._encoder

    def _new_encoder(self, mode):
        missing = dependencies_missing()
        if missing:
            raise EngineUnavailable(mode, 'semantic_dependencies_missing',
                                    f'Python packages missing: {missing}. Install requirements-semantic.txt.')
        problems = check_model_files(full_hash=True)
        if problems:
            raise EngineUnavailable(mode, 'semantic_model_unavailable',
                                    f'Pinned model intfloat/multilingual-e5-small @614241f6 not usable in '
                                    f'{hf_hub_cache()}: {problems[:5]}. See docs/OPERATIONS.md §6.')
        if self.preflight and 'torch' not in sys.modules:
            try:
                self.torch_preflight = preflight_torch()
            except EngineUnavailable as e:
                e.mode = mode
                self._event(kind='refused', engine=mode, reason=e.reason, detail=e.detail[:500])
                raise
            if len(self.torch_preflight) > 1:
                self._event(kind='torch_preflight_retried', attempts=self.torch_preflight)
        _frozen_paths()
        from basira_sem import registry
        from basira_sem.encoder import HFEncoder
        t0 = time.perf_counter()
        try:
            enc = HFEncoder(registry.model(APPROVED_MODEL_KEY), threads=os.cpu_count())
        except Exception as e:  # noqa: BLE001 -- reported precisely, never hidden or replaced
            raise EngineUnavailable(mode, 'semantic_model_unavailable',
                                    f'model load failed: {type(e).__name__}: {str(e)[:300]}') from e
        self._event(kind='loaded', engine='embedding_model', seconds=round(time.perf_counter() - t0, 2))
        return enc

    def semantic(self, mode='semantic'):
        if self._semantic is None:
            _frozen_paths()
            if self._encoder is None:           # same order as status(): dependencies, model, index
                missing = dependencies_missing()
                if missing:
                    raise EngineUnavailable(mode, 'semantic_dependencies_missing',
                                            f'Python packages missing: {missing}. Install requirements-semantic.txt.')
                problems = check_model_files(full_hash=False)
                if problems:
                    raise EngineUnavailable(mode, 'semantic_model_unavailable',
                                            f'Pinned model intfloat/multilingual-e5-small @614241f6 not usable in '
                                            f'{hf_hub_cache()}: {problems[:5]}. See docs/OPERATIONS.md §6.')
            try:
                index_dir, man = select_index(self.roots, self.fingerprint())
            except EngineUnavailable as e:
                e.mode = mode                   # report the engine the caller asked for (semantic or hybrid)
                raise
            enc = self._load_encoder(mode)
            from basira_sem.index import IndexRefused
            try:
                self._semantic = _SemanticAdapter(self.db_path, index_dir, enc)
            except IndexRefused as e:
                raise EngineUnavailable(mode, 'semantic_index_incompatible', str(e)) from e
            self._semantic.index_dir = str(index_dir)
            self._event(kind='loaded', engine='semantic_index', index_id=man['index_id'], release_id=self.release_id)
        return self._semantic

    def hybrid(self):
        if self._hybrid is None:
            sem = self.semantic('hybrid')
            hy_engine, _, _ = frozen_modules()
            self._hybrid = hy_engine.HybridEngine(self.db_path, cfg=hy_engine.HY9, semantic=sem,
                                                  lexical_fallback=False)
            self._event(kind='loaded', engine='hybrid', release_id=self.release_id)
        return self._hybrid

    # -------------------------------------------------------------- status (never loads anything heavy)
    def status(self, check_index=True):
        out = {}
        sem_loaded = self._semantic is not None
        common = {'model': None, 'index_id': None, 'reason': None, 'detail': None}
        out['lexical'] = {'engine_id': ENGINE_IDS['lexical'], 'default': DEFAULT_MODE == 'lexical', 'loaded': self._lexical is not None,
                          'available': True, 'requires_model': False, **common}
        for mode in ('semantic', 'hybrid'):
            loaded = sem_loaded if mode == 'semantic' else self._hybrid is not None
            st = {'engine_id': SEMANTIC_ID_V2 if mode == 'semantic' else ENGINE_IDS[mode], 'default': DEFAULT_MODE == mode, 'loaded': loaded, 'requires_model': True,
                  **common, 'model': 'intfloat/multilingual-e5-small@614241f622f53c4eeff9890bdc4f31cfecc418b3'}
            if sem_loaded:
                st.update(available=True, index_id=self._semantic.index_id)
            else:
                reason = detail = None
                missing = dependencies_missing()
                if missing:
                    reason, detail = 'semantic_dependencies_missing', f'missing packages: {missing}'
                elif check_model_files(full_hash=False):
                    reason, detail = 'semantic_model_unavailable', '; '.join(check_model_files(full_hash=False)[:5])
                elif check_index:
                    try:
                        _, man = select_index(self.roots, self.fingerprint(), verify_files=False)
                        st['index_id'] = man['index_id']
                    except EngineUnavailable as e:
                        reason, detail = e.reason, e.detail
                st.update(available=reason is None, reason=reason, detail=detail)
            out[mode] = st
        return out

    # -------------------------------------------------------------- retrieval
    def run(self, mode, query, top_k, types):
        """Rank with the requested engine. Returns (entries, info). Entries carry document_id and the engine's own
        rank signals; full rows are added by the caller. No other engine is ever substituted.

        Without a material-type filter: the frozen V1 engines, unchanged. With a filter, lexical and hybrid use the S8.1
        V2 engines (filter during candidate generation, reference/type conflict check). Semantic is E_SEMANTIC_V2: the
        frozen E4 reference guard first; any other query gets the unchanged E_SEMANTIC_V1 ranking (its frozen rank()
        already masks types before its top-k cut)."""
        if mode not in MODES:
            raise ValueError(mode)
        types = sorted(set(types or ())) or None
        v2 = bool(types) and mode in ENGINE_IDS_V2
        _, evidence, _ = frozen_modules()
        loaders = {'lexical': self.lexical_v2 if v2 else self.lexical, 'semantic': self.semantic,
                   'hybrid': self.hybrid_v2 if v2 else self.hybrid}
        loaders[mode]()                                         # load outside timing
        t0 = time.perf_counter()
        info = {'route': None, 'semantic_invoked': False, 'reference': None, 'index_id': None,
                'engine_id': ENGINE_IDS_V2[mode] if v2 else SEMANTIC_ID_V2 if mode == 'semantic' else ENGINE_IDS[mode],
                'filter_stage': None if not types else FILTER_STAGE['v2' if v2 else 'semantic']}
        if v2:
            lexad = self.lexical_v2()
            lexad.engine.types = types
            if mode == 'hybrid':
                self._hybrid_v2.semantic.types = types
        try:
            if mode == 'hybrid':
                eng = self.hybrid_v2() if v2 else self.hybrid()
                conflict = lexad.engine.type_conflict(query) if v2 else None
                if conflict is not None:            # stop before routing: Q2 would otherwise send it to fusion
                    entries, log = [], {'invalid': [], 'disabled': [], 'type_filtered': [], 'budget_skips': [],
                                        'budget_skips_before_10': 0, 'chars_used': 0}
                    info.update(route='reference_failed', method='reference_type_mismatch',
                                reference=self._reference_conflict(conflict), index_id=eng.semantic.index_id,
                                evidence_log=log)
                else:
                    out = eng.search(query, top_k=top_k, types=types)
                    entries = out['results']
                    info.update(route=out['route'], semantic_invoked=out['semantic_invoked'],
                                index_id=eng.semantic.index_id,
                                method='hybrid_fused' if out['route'] == 'hybrid' else self._lex_method(out['status']),
                                reference=self._reference_from_hybrid(out), evidence_log=out['evidence_log'])
            elif mode == 'lexical':
                from basira_hybrid.engine import _lexical_only
                ad = self.lexical_v2() if v2 else self.lexical()
                lex = ad.candidates(query, 10 ** 9, with_scores=False)
                d = _lexical_only(lex)
                entries, log = evidence.finalize(ad.db, d['order'], top_k=top_k, types=types)
                ref = (self._reference_conflict(lex['info']) if lex['strategy'] == 'reference_type_mismatch'
                       else self._reference_from_lex(lex))
                info.update(route='lexical', method=self._lex_method(lex['strategy']), reference=ref,
                            evidence_log=log)
            else:
                sem = self.semantic()
                con = self.lexical().db
                from .filtered import semantic_reference_guard
                g = semantic_reference_guard(con, self.lexical().engine.collections, query, types)
                if g is not None:           # E_SEMANTIC_V2: explicit reference, the dense model is not called
                    order = [{'document_id': g['target']}] if g['status'] == 'resolved' else []
                    entries, log = evidence.finalize(con, order, top_k=top_k, types=types)
                    ref = {'detected': True, 'status': g['status']}
                    if g['status'] == 'type_mismatch':
                        ref = self._reference_conflict(g)
                    elif g.get('candidates'):
                        ref['candidates'] = g['candidates']
                    method = {'resolved': 'exact_reference', 'not_found': 'reference_not_found',
                              'ambiguous': 'reference_ambiguous',
                              'type_mismatch': 'reference_type_mismatch'}[g['status']]
                    info.update(route='reference' if g['status'] == 'resolved' else 'reference_failed',
                                method=method, reference=ref, index_id=sem.index_id, evidence_log=log)
                else:                       # not a reference: E_SEMANTIC_V1 ranking, unchanged
                    qv = sem.encode(query)
                    ranked = sem.index.rank(qv, k=SEMANTIC_DEPTH, types=types)
                    order = []
                    for i, r in enumerate(ranked, 1):
                        c = sem.index.chunks[r['best_chunk']]
                        order.append({'document_id': r['document_id'], 'semantic_rank': i,
                                      'semantic_score': r['score'],
                                      'best_chunk': {'chunk_index': r['best_chunk_index'], 'n_chunks': r['n_chunks'],
                                                     'char_start': c['char_start'], 'char_end': c['char_end']}})
                    entries, log = evidence.finalize(con, order, top_k=top_k, types=types)
                    info.update(route='semantic', semantic_invoked=True, method='semantic_dense',
                                index_id=sem.index_id, reference={'detected': False, 'status': None},
                                evidence_log=log)
        finally:
            if v2:
                self._lexical_v2.engine.types = None
                if self._hybrid_v2 is not None:
                    self._hybrid_v2.semantic.types = None
        info['elapsed_ms'] = round((time.perf_counter() - t0) * 1000, 1)
        return entries, info

    @staticmethod
    def _reference_conflict(i):
        return {'detected': True, 'status': 'type_mismatch',
                'detail': 'The requested reference is a document of another material type than the filter; '
                          'no matching evidence. Other documents are not returned for it.',
                'reference_material_types': i.get('reference_material_types', []),
                'requested_material_types': i.get('requested_material_types', [])}

    @staticmethod
    def _lex_method(strategy):
        return strategy if strategy else 'no_evidence'

    @staticmethod
    def _reference_from_lex(lex):
        s, i = lex['strategy'], lex.get('info') or {}
        if 'reference' not in i:
            return {'detected': False, 'status': None}
        status = {'exact_reference': 'resolved', 'exact_reference_plus_lexical': 'resolved',
                  'reference_not_found': 'not_found', 'reference_ambiguous': 'ambiguous'}.get(s, s)
        out = {'detected': True, 'status': status}
        if i.get('reference_candidates'):
            out['candidates'] = i['reference_candidates']
        return out

    @staticmethod
    def _reference_from_hybrid(out):
        r = out['reference']
        if not r['detected']:
            return {'detected': False, 'status': None}
        st = r['status']
        return {'detected': True, 'status': {'reference_not_found': 'not_found',
                                             'reference_ambiguous': 'ambiguous'}.get(st, st)}
