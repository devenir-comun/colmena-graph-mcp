try:
    import missing_beta
except ImportError:
    missing_beta = None
def beta_load():
    return missing_beta
