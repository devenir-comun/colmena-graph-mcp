class Alpha {
  void sync() { synchronized (this) { notifyAll(); } }
}
