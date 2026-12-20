class Beta:
    @property
    def size(self):
        return 1
    @staticmethod
    def make():
        return Beta()
    @classmethod
    def create(cls):
        return cls()
