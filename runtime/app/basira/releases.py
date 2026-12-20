"""Release management: one immutable knowledge.db per release, an atomically switched ACTIVE
pointer, a single-writer lock, validation before activation, and rollback.

Layout of a data directory:
  ACTIVE.json                      {"release_id", "previous_release_id", "activated_at"}
  releases/<release_id>/knowledge.db
  releases/<release_id>/release_manifest.json
  history.jsonl                    activation / rollback / failure events (append only)
  staging/<release_id>/            working copy while a release is being built (removed on failure)
  batches/<batch_id>/              ingestion decisions, rejected and quarantined records
  update.lock                      present while an update runs (O_EXCL create)
  journal/<release_id>.json        permanent change journal: every applied change of every release
                                   (documents as written, new identities, provenance, registry entries).
                                   canonical export + journal chain = full restore (see journal.py)
  runtime.db                       receipts (see runtime.py) — never inside a release
"""
import json
import os
import shutil
import time
import uuid
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path

from basira_canonical.hashing import sha256_file

from . import knowledge as K
from .errors import KnowledgeUnavailable, LockError, ReleaseError

FAULT_POINTS = ('copy', 'apply', 'validate', 'activate')


class InjectedFault(RuntimeError):
    """Raised only by tests through the `fault` argument."""


def atomic_write_json(path, value):
    path = Path(path)
    tmp = path.with_name(f'.{path.name}.{uuid.uuid4().hex}.tmp')
    with open(tmp, 'w', encoding='utf-8', newline='\n') as fh:
        json.dump(value, fh, ensure_ascii=False, indent=2, sort_keys=True)
        fh.write('\n')
        fh.flush()
        os.fsync(fh.fileno())
    for attempt in range(50):          # Windows: a reader may hold the target open for a moment
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            time.sleep(0.02 * (attempt + 1))
    os.replace(tmp, path)


class ReleaseStore:
    def __init__(self, data_dir):
        self.root = Path(data_dir).resolve()
        self.releases = self.root / 'releases'
        self.staging = self.root / 'staging'
        self.batches = self.root / 'batches'
        self.active_file = self.root / 'ACTIVE.json'
        self.history_file = self.root / 'history.jsonl'
        self.lock_file = self.root / 'update.lock'
        self.runtime_db = self.root / 'runtime.db'

    # ------------------------------------------------------------ reading
    def active(self):
        """The active pointer, read once per engine call (release pinning)."""
        for attempt in range(5):
            try:
                return json.loads(self.active_file.read_text(encoding='utf-8'))
            except FileNotFoundError:
                raise KnowledgeUnavailable('No active knowledge release') from None
            except (PermissionError, json.JSONDecodeError):
                time.sleep(0.01 * (attempt + 1))
        raise KnowledgeUnavailable('Active release pointer unreadable')

    def active_id(self):
        return self.active()['release_id']

    def db_path(self, release_id):
        return self.releases / release_id / 'knowledge.db'

    def manifest(self, release_id):
        path = self.releases / release_id / 'release_manifest.json'
        if not path.is_file():
            raise ReleaseError(f'Unknown release {release_id}')
        return json.loads(path.read_text(encoding='utf-8'))

    def list(self):
        out = []
        if self.releases.is_dir():
            for d in sorted(self.releases.iterdir()):
                if (d / 'release_manifest.json').is_file():
                    m = self.manifest(d.name)
                    out.append({k: m.get(k) for k in ('release_id', 'parent_release_id', 'created_at', 'kind',
                                                      'status', 'change_summary')})
        try:
            active = self.active_id()
        except KnowledgeUnavailable:
            active = None
        for r in out:
            r['active'] = r['release_id'] == active
        return out

    def history(self):
        if not self.history_file.is_file():
            return []
        return [json.loads(x) for x in self.history_file.read_text(encoding='utf-8').splitlines() if x.strip()]

    def _event(self, **event):
        event['at'] = K.utc_now()
        with open(self.history_file, 'a', encoding='utf-8', newline='\n') as fh:
            fh.write(json.dumps(event, ensure_ascii=False, sort_keys=True) + '\n')
            fh.flush()
            os.fsync(fh.fileno())

    # ------------------------------------------------------------ writing
    @contextmanager
    def lock(self, purpose, wait=0.0):
        """Single-writer lock. wait > 0: retry for up to `wait` seconds before giving up."""
        self.root.mkdir(parents=True, exist_ok=True)
        deadline = time.monotonic() + wait
        while True:
            try:
                fd = os.open(self.lock_file, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                break
            except FileExistsError:
                if time.monotonic() < deadline:
                    time.sleep(0.05)
                    continue
                raise LockError(f'Another update holds {self.lock_file} — wait for it to finish. If no update is running '
                            f'(e.g. after a crash), inspect and delete that file manually.') from None
        try:
            os.write(fd, json.dumps({'pid': os.getpid(), 'purpose': purpose, 'since': K.utc_now()}).encode())
            os.close(fd)
            yield
        finally:
            try:
                self.lock_file.unlink()
            except FileNotFoundError:
                pass

    @staticmethod
    def new_release_id():
        return 'rel-' + datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S') + '-' + uuid.uuid4().hex[:6]

    def journal_path(self, release_id):
        return self.root / 'journal' / f'{release_id}.json'

    def _finish(self, release_id, stage, db_file, base, kind, summary, validation, activate, fault, journal_ops):
        manifest = {'release_id': release_id, 'parent_release_id': base, 'created_at': K.utc_now(), 'kind': kind,
                    'knowledge_schema': K.KNOWLEDGE_SCHEMA, 'status': 'validated', 'change_summary': summary,
                    'validation': validation, 'db_bytes': db_file.stat().st_size, 'db_sha256': sha256_file(db_file)}
        with closing(K.connect_readonly(db_file)) as db:
            manifest['counts'] = K.counts(db)
        atomic_write_json(stage / 'release_manifest.json', manifest)
        # Permanent journal entry, written before the release becomes visible.
        self.journal_path(release_id).parent.mkdir(parents=True, exist_ok=True)
        atomic_write_json(self.journal_path(release_id), {
            'release_id': release_id, 'parent_release_id': base, 'kind': kind, 'created_at': manifest['created_at'],
            'journal_format': 'basira-journal-1', 'operations': journal_ops,
            'result': {'documents': manifest['counts']['documents'], 'provenance': manifest['counts']['provenance'],
                       'identity_map': manifest['counts']['identity_map']}})
        self.releases.mkdir(parents=True, exist_ok=True)
        os.replace(stage, self.releases / release_id)
        self._event(event='release_created', release_id=release_id, parent=base, kind=kind)
        if activate:
            self._activate(release_id, fault=fault)
        return manifest

    def create(self, apply, *, kind, activate=True, fault=None, from_scratch=None, lock_wait=0.0):
        """Build a new release.

        apply(db, release_id) runs inside one write transaction on a private copy of the active
        release, under the lock, and returns (change_summary, changed_document_ids, journal_ops). If it raises, or validation
        fails, the copy is deleted and the active release is untouched.
        from_scratch(path, release_id) builds the very first release instead of copying."""
        if fault and fault not in FAULT_POINTS:
            raise ValueError(fault)
        with self.lock(kind, wait=lock_wait):
            base = None
            if from_scratch is None:
                base = self.active_id()
            release_id = self.new_release_id()
            stage = self.staging / release_id
            stage.mkdir(parents=True)
            db_file = stage / 'knowledge.db'
            try:
                if from_scratch is not None:
                    from_scratch(db_file, release_id)
                    summary, changed, full = {'kind': kind}, None, True
                    with closing(K.connect_readonly(db_file)) as rdb:
                        journal_ops = [{'op': 'initial_build', 'origin': K.get_info(rdb, 'origin')}]
                else:
                    # Copying the immutable active file is safe while readers use it.
                    shutil.copyfile(self.db_path(base), db_file)
                    if fault == 'copy':
                        raise InjectedFault('copy')
                    db = K.connect_writable(db_file)
                    try:
                        db.execute('BEGIN IMMEDIATE')
                        K.set_info(db, 'release_id', release_id)
                        K.set_info(db, 'parent_release_id', base)
                        K.set_info(db, 'created_at', K.utc_now())
                        summary, changed, journal_ops = apply(db, release_id)
                        if fault == 'apply':
                            raise InjectedFault('apply')
                        K.set_info(db, 'change_summary', summary)
                        db.execute('COMMIT')
                    except BaseException:
                        if db.in_transaction:
                            db.execute('ROLLBACK')
                        raise
                    finally:
                        db.close()
                    full = False
                db = K.connect_writable(db_file)
                try:
                    if fault == 'validate':
                        db.execute('UPDATE documents SET text_hash=? WHERE doc_rowid=(SELECT min(doc_rowid) FROM documents)',
                                   ('0' * 64,))   # corrupt the working copy only
                        changed = list(changed or ()) + [db.execute(
                            'SELECT document_id FROM documents ORDER BY doc_rowid LIMIT 1').fetchone()[0]]
                    validation = K.validate_release_db(db, check_ids=changed, full_hash_check=full)
                finally:
                    db.close()
                return self._finish(release_id, stage, db_file, base, kind, summary, validation, activate, fault,
                                    journal_ops)
            except BaseException as exc:
                shutil.rmtree(stage, ignore_errors=True)
                if not (self.releases / release_id / 'release_manifest.json').is_file():
                    self._event(event='release_failed', release_id=release_id, parent=base, kind=kind,
                                error=type(exc).__name__, detail=str(exc)[:300])
                raise

    def _activate(self, release_id, fault=None, event='activated'):
        manifest = self.manifest(release_id)
        if manifest.get('status') != 'validated' or manifest.get('validation', {}).get('status') != 'passed':
            raise ReleaseError(f'Release {release_id} is not validated')
        db_file = self.db_path(release_id)
        if sha256_file(db_file) != manifest['db_sha256']:
            raise ReleaseError(f'Release {release_id} database does not match its manifest')
        if fault == 'activate':
            self._event(event='activation_failed', release_id=release_id, detail='injected fault')
            raise InjectedFault('activate')
        try:
            current = self.active_id()
        except KnowledgeUnavailable:
            current = None
        atomic_write_json(self.active_file, {'release_id': release_id, 'previous_release_id': current,
                                             'activated_at': K.utc_now()})
        self._event(event=event, release_id=release_id, previous_release_id=current)

    def activate(self, release_id):
        with self.lock('activate'):
            self._activate(release_id)

    def rollback(self, to=None):
        """Re-activate the previous release (or `to`). Releases are never deleted automatically."""
        with self.lock('rollback'):
            active = self.active()
            target = to or active.get('previous_release_id')
            if not target:
                raise ReleaseError('No previous release to roll back to')
            if target == active['release_id']:
                raise ReleaseError('Target release is already active')
            self._activate(target, event='rolled_back')
            return target
