class Gamma {
public:
  virtual int act() = 0;
};
class GammaImpl : public Gamma {
public:
  int act() override { return 1; }
};
