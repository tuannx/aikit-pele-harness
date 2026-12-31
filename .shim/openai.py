class APIError(Exception):
    def __init__(self, *a, status_code=None, **kw):
        super().__init__(*a)
        self.status_code = status_code


class BadRequestError(APIError):
    def __init__(self, message="", response=None, body=None, **kw):
        super().__init__(message)
        self.response = response
        self.body = body
        self.status_code = getattr(response, "status_code", 400)


class AsyncOpenAI:
    def __init__(self, *a, **kw):
        self.kw = kw
