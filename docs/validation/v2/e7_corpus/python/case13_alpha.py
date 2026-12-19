def alpha_outer2():
    class Inner:
        def run(self):
            return 1
    return Inner
