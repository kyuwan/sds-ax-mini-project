@Library('ci-lib') _
pipeline {
  agent { label 'linux' }
  stages {
    stage('Build') {
      steps {
        buildApp()
      }
    }
  }
}
