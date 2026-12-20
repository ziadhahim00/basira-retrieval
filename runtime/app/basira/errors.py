"""Exception types shared by every layer."""


class BasiraError(Exception):
    """Base class. `code` is a stable machine-readable error code."""
    code = 'error'

    def __init__(self, detail, code=None):
        super().__init__(detail)
        self.detail = detail
        if code:
            self.code = code


class ContractError(BasiraError):
    """Invalid input at a public interface (HTTP 400 / MCP isError / CLI exit 2)."""
    code = 'invalid_request'

    def __init__(self, detail, field=None, code=None):
        super().__init__(detail, code)
        self.field = field


class KnowledgeUnavailable(BasiraError):
    """No active release, or the release database cannot be opened."""
    code = 'knowledge_unavailable'


class ReleaseError(BasiraError):
    code = 'release_error'


class LockError(ReleaseError):
    code = 'update_in_progress'
