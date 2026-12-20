class Gamma {
  void sync() { synchronized (this) { notifyAll(); } }
}
