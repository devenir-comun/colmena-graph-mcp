class Beta {
  static class Inner {
    void run() {}
  }
  void outer() { new Inner().run(); }
}
