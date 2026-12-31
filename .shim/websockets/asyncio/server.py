async def serve(*a, **kw):
    raise RuntimeError("websockets shim: server disabled in tests")
