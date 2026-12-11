pipeline {
    agent any
    
    environment {
        GRADLE_OPTS = '-Dorg.gradle.daemon=false'
        ARTIFACT_PATH = 'build/libs/*.jar'
        NOTIFICATION_EMAIL = 'team-dev@example.com'
    }
    
    stages {
        stage('Checkout') {
            steps {
                checkout scm
            }
        }
        
        stage('Matrix Test') {
            matrix {
                axes {
                    axis {
                        name 'JDK_VERSION'
                        values '17', '21'
                    }
                }
                agent {
                    docker {
                        image "eclipse-temurin:${JDK_VERSION}-jdk"
                        reuseNode true
                    }
                }
                stages {
                    stage('Build') {
                        steps {
                            sh './gradlew clean build -x test'
                        }
                    }
                    stage('Test') {
                        steps {
                            sh './gradlew test'
                        }
                        post {
                            always {
                                junit 'build/test-results/test/*.xml'
                            }
                        }
                    }
                }
            }
        }
        
        stage('Integration Test') {
            when {
                branch 'main'
            }
            steps {
                sh './gradlew integrationTest'
            }
        }
        
        stage('Parallel Analysis') {
            when {
                expression { env.BRANCH_NAME == 'main' || env.BRANCH_NAME.startsWith('release/') }
            }
            parallel {
                stage('Code Coverage') {
                    steps {
                        sh './gradlew jacocoTestReport'
                        publishHTML([
                            reportDir: 'build/reports/jacoco/test/html',
                            reportFiles: 'index.html',
                            reportName: 'Coverage Report'
                        ])
                    }
                }
                stage('Static Analysis') {
                    steps {
                        sh './gradlew checkstyleMain'
                        recordIssues(tools: [checkStyle(pattern: 'build/reports/checkstyle/*.xml')])
                    }
                }
                stage('Security Scan') {
                    steps {
                        sh './gradlew dependencyCheckAnalyze'
                    }
                }
            }
        }
        
        stage('Package') {
            when {
                anyOf {
                    branch 'main'
                    branch 'develop'
                }
            }
            steps {
                sh './gradlew bootJar'
            }
        }
        
        stage('Archive Artifacts') {
            when {
                branch 'main'
            }
            steps {
                archiveArtifacts artifacts: 'build/libs/*.jar', fingerprint: true
                archiveArtifacts artifacts: 'build/reports/**/*', allowEmptyArchive: true
            }
        }
        
        stage('Deploy to Staging') {
            when {
                allOf {
                    branch 'main'
                    environment name: 'DEPLOY_ENABLED', value: 'true'
                }
            }
            steps {
                echo 'Deploying to staging environment'
                sh 'echo "Deployment simulation for staging"'
            }
        }
    }
    
    post {
        always {
            cleanWs()
            echo 'Pipeline execution completed'
        }
        success {
            emailext(
                subject: "SUCCESS: Job '${env.JOB_NAME} [${env.BUILD_NUMBER}]'",
                body: "Good news! The build ${env.BUILD_URL} completed successfully.",
                to: "${env.NOTIFICATION_EMAIL}"
            )
        }
        failure {
            emailext(
                subject: "FAILURE: Job '${env.JOB_NAME} [${env.BUILD_NUMBER}]'",
                body: "Build ${env.BUILD_URL} failed. Please check the logs.",
                to: "${env.NOTIFICATION_EMAIL}"
            )
            script {
                if (env.BRANCH_NAME == 'main') {
                    echo 'Sending critical failure notification to Slack'
                }
            }
        }
        unstable {
            emailext(
                subject: "UNSTABLE: Job '${env.JOB_NAME} [${env.BUILD_NUMBER}]'",
                body: "Build ${env.BUILD_URL} is unstable. Some tests may have failed.",
                to: "${env.NOTIFICATION_EMAIL}"
            )
        }
    }
}
