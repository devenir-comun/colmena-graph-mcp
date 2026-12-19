class Beta {
public:
  virtual int act() = 0;
};
class BetaImpl : public Beta {
public:
  int act() override { return 1; }
};
