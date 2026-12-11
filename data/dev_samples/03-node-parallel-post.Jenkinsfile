pipeline {
    agent any
    
    options {
        timestamps()
        timeout(time: 1, unit: 'HOURS')
        buildDiscarder(logRotator(numToKeepStr: '10'))
    }
    
    environment {
        NODE_VERSION = '18'
        SLACK_CHANNEL = '#build-notifications'
        PROJECT_NAME = 'sample-webapp'
    }
    
    stages {
        stage('Checkout') {
            steps {
                checkout scm
                echo "Building ${env.PROJECT_NAME} - Branch: ${env.BRANCH_NAME}"
            }
        }
        
        stage('Setup Node') {
            steps {
                script {
                    sh '''
                        node --version
                        npm --version
                    '''
                }
            }
        }
        
        stage('Install Dependencies') {
            steps {
                script {
                    // npm 의존성 캐시 사용
                    sh '''
                        if [ -d "$HOME/.npm" ]; then
                            echo "Using npm cache"
                        fi
                        npm ci --cache $HOME/.npm
                    '''
                }
            }
        }
        
        stage('Quality Checks') {
            parallel {
                stage('Lint') {
                    steps {
                        script {
                            sh 'npm run lint'
                        }
                    }
                }
                
                stage('Test') {
                    steps {
                        script {
                            sh 'npm run test -- --coverage'
                        }
                    }
                    post {
                        always {
                            junit 'test-results/**/*.xml'
                            publishHTML([
                                reportDir: 'coverage',
                                reportFiles: 'index.html',
                                reportName: 'Coverage Report'
                            ])
                        }
                    }
                }
            }
        }
        
        stage('Build') {
            steps {
                script {
                    sh 'npm run build'
                }
            }
        }
        
        stage('Archive') {
            steps {
                archiveArtifacts artifacts: 'dist/**/*', fingerprint: true
            }
        }
    }
    
    post {
        always {
            echo 'Pipeline execution completed'
            cleanWs()
        }
        
        success {
            script {
                // Slack 알림
                slackSend(
                    channel: env.SLACK_CHANNEL,
                    color: 'good',
                    message: "SUCCESS: Job '${env.JOB_NAME} [${env.BUILD_NUMBER}]' (${env.BUILD_URL})"
                )
                
                // 이메일 알림
                emailext(
                    subject: "Build Success - ${env.PROJECT_NAME} #${env.BUILD_NUMBER}",
                    body: """Build completed successfully.
                    
                    Project: ${env.PROJECT_NAME}
                    Build: ${env.BUILD_NUMBER}
                    Branch: ${env.BRANCH_NAME}
                    
                    View details: ${env.BUILD_URL}""",
                    to: 'team-frontend@example.com',
                    mimeType: 'text/plain'
                )
            }
        }
        
        failure {
            script {
                // Slack 알림
                slackSend(
                    channel: env.SLACK_CHANNEL,
                    color: 'danger',
                    message: "FAILED: Job '${env.JOB_NAME} [${env.BUILD_NUMBER}]' (${env.BUILD_URL})"
                )
                
                // 이메일 알림
                emailext(
                    subject: "Build Failed - ${env.PROJECT_NAME} #${env.BUILD_NUMBER}",
                    body: """Build failed. Please check the console output.
                    
                    Project: ${env.PROJECT_NAME}
                    Build: ${env.BUILD_NUMBER}
                    Branch: ${env.BRANCH_NAME}
                    
                    Console: ${env.BUILD_URL}console""",
                    to: 'team-frontend@example.com',
                    mimeType: 'text/plain'
                )
            }
        }
    }
}
