async def gamma_run():
    async with ctx_gamma():
        await step_gamma()
def step_gamma():
    pass
class ctx_gamma:
    async def __aenter__(self):
        return self
    async def __aexit__(self, *args):
        return False
