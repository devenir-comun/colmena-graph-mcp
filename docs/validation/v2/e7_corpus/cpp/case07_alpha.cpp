class Alpha {
public:
  int compute() { auto f = []() { return 1; }; return f(); }
};
