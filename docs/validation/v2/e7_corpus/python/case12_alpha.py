async def alpha_run():
    async with ctx_alpha():
        await step_alpha()
def step_alpha():
    pass
class ctx_alpha:
    async def __aenter__(self):
        return self
    async def __aexit__(self, *args):
        return False
