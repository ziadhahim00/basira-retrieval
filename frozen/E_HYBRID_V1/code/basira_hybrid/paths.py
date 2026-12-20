"""Locations of the frozen inputs used by Sprint 6. Everything can be overridden with environment variables, so the
same code runs on a rebuilt container. Nothing under these paths is ever written by Sprint 6 code, except SPRINT6.
"""
import os
import sys
from pathlib import Path

P01 = Path(os.environ.get('BASIRA_P01', '/mnt/project-files/P01'))
SPRINT6 = P01 / 'sprint6'
FROZEN_LEXICAL = P01 / 'frozen' / 'E_LEXICAL_V1'
FROZEN_SEMANTIC = P01 / 'frozen' / 'E_SEMANTIC_V1'
E0_CODE = P01 / 'sprint2' / 'basira'          # E0-unified code (helpers imported by the lexical engine)
SPRINT3 = P01 / 'sprint3'                       # metrics.py + queries_dev.jsonl
DEV_QUERIES = SPRINT3 / 'queries_dev.jsonl'
INDEX_ID = 'S1-multilingual-e5-small-C1-tok256-o32-v1-b18011771d'
INDEX_DIR = Path(os.environ.get('BASIRA_INDEX', str(P01 / 'sprint5' / 'semantic_indexes' / INDEX_ID)))
DB = Path(os.environ.get('BASIRA_DB', '/home/user/s6/data/releases/rel-20261220T054706-0be7c6/knowledge.db'))
HF_HOME = os.environ.get('HF_HOME', '/home/user/s6/hf_cache')
JUDGMENTS_V3 = FROZEN_SEMANTIC / 'judgments' / 'exploratory_ai_qrels_v3.jsonl'
KNOWLEDGE_FINGERPRINT = 'b18011771dd1fb7cb9fbb32bbed53cad8ef569ab0b617d917c969cd73a43ef66'


def setup_sys_path():
    """Import order: frozen lexical code, frozen semantic code, E0 helpers, Sprint 3 metrics. All read-only."""
    for p in (FROZEN_LEXICAL / 'code', FROZEN_SEMANTIC / 'code', E0_CODE, SPRINT3):
        if str(p) not in sys.path:
            sys.path.insert(0, str(p))
    sys.dont_write_bytecode = True     # never write __pycache__ into the frozen folders
