"""Sprint 8 test helpers.

Two kinds of knowledge base are used:
  * temporary test stores (support.test_store: a byte-identical subset of the approved canonical export) for
    everything that writes: ingestion of SYNTHETIC records, releases, index updates. A small semantic index is built
    for such a store with the real pinned model through the product command (`index build`), cached per process.
  * the real release (full canonical S0 build) and the real E_SEMANTIC_V1 index, read-only, for the real-engine
    HTTP / MCP / CLI tests. They need:
        BASIRA_REAL_DATA    data directory holding the active full release (launch.py build --canonical ...)
        BASIRA_INDEX_ROOTS  folder(s) holding the E_SEMANTIC_V1 index (P01/sprint5/semantic_indexes)
        HF_HOME             model cache with intfloat/multilingual-e5-small @614241f6
    Without them those tests are skipped with that reason (the run log shows it).
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from support import ROOT, test_store

from basira.engines import check_model_files, dependencies_missing

REAL_DATA = os.environ.get('BASIRA_REAL_DATA')
LAUNCH = ROOT / 'launch.py'
_CACHE = {}


def semantic_ready():
    return not dependencies_missing() and not check_model_files(full_hash=False)


def require_semantic():
    if not semantic_ready():
        raise unittest.SkipTest('semantic dependencies or the pinned model are not installed (HF_HOME)')


def require_real():
    if not REAL_DATA:
        raise unittest.SkipTest('BASIRA_REAL_DATA not set (real release + real index tests)')
    require_semantic()


def index_args(action, **kw):
    return argparse.Namespace(action=action, out=kw.get('out'), index=kw.get('index'), source=kw.get('source'),
                              batch_size=kw.get('batch_size', 16))


def semantic_test_store():
    """A test store whose active release has a complete index under <data>/semantic_indexes (real model)."""
    require_semantic()
    from basira.engine import Engine
    from basira.index_admin import run_index_command
    if 'semantic_base' not in _CACHE:
        store = test_store()
        eng = Engine(store.root)
        rep = run_index_command(eng, index_args('build'))
        assert rep['status'] == 'complete', rep
        _CACHE['semantic_base'] = store.root
    work = Path(tempfile.mkdtemp(prefix='basira-s8-'))
    shutil.copytree(_CACHE['semantic_base'], work / 'data')
    from basira.releases import ReleaseStore
    return ReleaseStore(work / 'data')


def cli(data, *args, env=None, input_text=None, timeout=600):
    e = dict(os.environ, **(env or {}))
    p = subprocess.run([sys.executable, '-I', '-B', str(LAUNCH), '--data', str(data), *args], capture_output=True,
                       text=True, env=e, input=input_text, timeout=timeout)
    out = None
    if p.stdout.strip():
        try:
            out = json.loads(p.stdout)
        except ValueError:
            out = p.stdout
    return p.returncode, out, p.stderr
