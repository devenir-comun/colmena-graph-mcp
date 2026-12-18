try:
    import missing_alpha
except ImportError:
    missing_alpha = None
def alpha_load():
    return missing_alpha
