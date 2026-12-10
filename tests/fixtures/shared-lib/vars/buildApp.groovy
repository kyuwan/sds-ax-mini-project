// 테스트용 Shared Library step: 앱을 빌드하고 산출물을 올린다.
def call() {
  sh 'make build'
  withCredentials([usernamePassword(credentialsId: 'artifact-upload', usernameVariable: 'UPLOAD_USER', passwordVariable: 'UPLOAD_PASS')]) {
    sh './gradlew publish'
  }
}
