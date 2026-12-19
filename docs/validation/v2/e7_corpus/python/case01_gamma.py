def gamma_outer():
    def gamma_inner():
        return gamma_leaf()
    return gamma_inner
def gamma_leaf():
    pass
