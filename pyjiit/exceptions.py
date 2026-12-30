class APIError(Exception): 
    pass

class LoginError(APIError):
    pass

class SessionError(Exception):
    pass

class SessionExpired(SessionError):
    pass

class NotLoggedIn(SessionError):
    pass

class Forbidden(SessionError):
    pass

class AccountAPIError(APIError):
    pass

class ServerUnavailable(APIError):
    """The portal answered 5xx, or 5xx with no readable error envelope."""
    def __init__(self, code: int, shape: str = "") -> None:
        self.code = code
        self.shape = shape
        super().__init__(f"server unavailable ({code})")

class ServerError(APIError):
    """The portal answered 5xx with an error page instead of an envelope."""
    def __init__(self, code: int, shape: str = "", error: str = None, detail: str = None) -> None:
        self.code = code
        self.shape = shape
        self.error = error
        self.detail = detail
        message = f"server error ({code})"
        if error:
            message += f": {error}"
        if detail:
            message += f": {detail}"
        super().__init__(message)

class EmptyResponse(APIError):
    def __init__(self, message: str = "empty response from the portal") -> None:
        super().__init__(message)

class Malformed(APIError):
    pass

class NetworkError(APIError):
    pass

class Untrusted(NetworkError):
    pass
