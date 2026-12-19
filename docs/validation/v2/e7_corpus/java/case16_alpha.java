class Alpha {
  void multi() throws Exception {
    try { act(); } catch (Exception e) { throw e; }
  }
  void act() {}
}
