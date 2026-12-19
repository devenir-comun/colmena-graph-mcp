try:
    import missing_gamma
except ImportError:
    missing_gamma = None
def gamma_load():
    return missing_gamma
