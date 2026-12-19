async def beta_run():
    async with ctx_beta():
        await step_beta()
def step_beta():
    pass
class ctx_beta:
    async def __aenter__(self):
        return self
    async def __aexit__(self, *args):
        return False
