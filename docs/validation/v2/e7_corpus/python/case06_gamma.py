class Gamma:
    @property
    def size(self):
        return 1
    @staticmethod
    def make():
        return Gamma()
    @classmethod
    def create(cls):
        return cls()
