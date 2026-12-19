class Beta {
  void sync() { synchronized (this) { notifyAll(); } }
}
