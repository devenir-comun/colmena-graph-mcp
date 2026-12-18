class Alpha:
    @property
    def size(self):
        return 1
    @staticmethod
    def make():
        return Alpha()
    @classmethod
    def create(cls):
        return cls()
