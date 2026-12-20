"""Model registry and chunking configurations (Sprint 5). Pinned revisions only; no 'main'."""
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent

MODELS = {
    'S1': {
        'model_id': 'intfloat/multilingual-e5-small',
        'revision': '614241f622f53c4eeff9890bdc4f31cfecc418b3',
        'dims': 384,
        'max_seq_length': 512,
        'pooling': 'mean',            # attention-masked average of last hidden states (model card)
        'normalize': True,
        'query_prefix': 'query: ',
        'passage_prefix': 'passage: ',
        'weights_file': 'model.safetensors',
        'license': 'MIT',
        'attribution': 'Wang et al., Multilingual E5 Text Embeddings (2024), intfloat/multilingual-e5-small',
        'trust_remote_code': False,
    },
    'S2': {
        'model_id': 'intfloat/multilingual-e5-base',
        'revision': 'd128750597153bb5987e10b1c3493a34e5a4502a',
        'dims': 768,
        'max_seq_length': 512,
        'pooling': 'mean',
        'normalize': True,
        'query_prefix': 'query: ',
        'passage_prefix': 'passage: ',
        'weights_file': 'model.safetensors',
        'license': 'MIT',
        'attribution': 'Wang et al., Multilingual E5 Text Embeddings (2024), intfloat/multilingual-e5-base',
        'trust_remote_code': False,
    },
    'S3': {
        'model_id': 'BAAI/bge-m3',
        'revision': '5617a9f61b028005a4858fdac845db406aefb181',
        'dims': 1024,
        'max_seq_length': 8192,
        'pooling': 'cls',             # dense_vecs = normalized [CLS] hidden state (FlagEmbedding BGEM3)
        'normalize': True,
        'query_prefix': '',           # BGE-M3 dense retrieval needs no instruction
        'passage_prefix': '',
        'weights_file': 'pytorch_model.bin',   # no safetensors in the main branch at this revision
        'license': 'MIT',
        'attribution': 'Chen et al., BGE M3-Embedding (2024), BAAI/bge-m3',
        'trust_remote_code': False,
        'optional': True,
    },
}

# Chunking configurations. Sizes are text-token targets for the chunk body; the title and prefix are
# added on top and the total is always checked against the model limit.
CHUNKING = {
    'C0': {'chunking_config_id': 'C0-doc-v1', 'kind': 'document', 'description':
           'one vector per document; title+text truncated at the model limit; truncation recorded'},
    'C1': {'chunking_config_id': 'C1-tok256-o32-v1', 'kind': 'token', 'target_tokens': 256, 'overlap_tokens': 32,
           'description': 'fixed token windows (256, overlap 32) for texts longer than 256 tokens'},
    'C2': {'chunking_config_id': 'C2-struct384-o64-v1', 'kind': 'structure', 'target_tokens': 384,
           'overlap_tokens': 64, 'description':
           'paragraph/sentence packing up to 384 tokens, overlap up to 64 tokens of whole trailing sentences'},
}


def model(key):
    if key not in MODELS:
        raise KeyError(f'unknown model key {key}; known: {sorted(MODELS)}')
    return dict(MODELS[key], key=key)


def chunking(key):
    if key not in CHUNKING:
        raise KeyError(f'unknown chunking key {key}; known: {sorted(CHUNKING)}')
    return dict(CHUNKING[key], key=key)


def dump(path):
    Path(path).write_text(json.dumps({'models': MODELS, 'chunking': CHUNKING}, ensure_ascii=False, indent=1),
                          encoding='utf-8')
