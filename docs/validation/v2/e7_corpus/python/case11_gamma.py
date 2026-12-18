def gamma_match(v):
    match v:
        case int() as n:
            return n
        case _:
            return 0
