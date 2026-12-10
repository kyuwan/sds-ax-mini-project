package org.example

// 테스트용 Shared Library 클래스
class Version implements Serializable {
  static String current() {
    return '1.0.0'
  }
}
