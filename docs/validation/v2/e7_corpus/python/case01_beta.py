def beta_outer():
    def beta_inner():
        return beta_leaf()
    return beta_inner
def beta_leaf():
    pass
