def alpha_outer():
    def alpha_inner():
        return alpha_leaf()
    return alpha_inner
def alpha_leaf():
    pass
