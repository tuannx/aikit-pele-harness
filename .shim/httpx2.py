class Request:
    def __init__(self, method, url, **kw):
        self.method = method
        self.url = url


class Response:
    def __init__(self, status_code, request=None, **kw):
        self.status_code = status_code
        self.request = request


class HTTPError(Exception):
    pass
