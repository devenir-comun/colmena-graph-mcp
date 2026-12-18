class Alpha {
public:
  virtual int act() = 0;
};
class AlphaImpl : public Alpha {
public:
  int act() override { return 1; }
};
