@Library('shared-pipeline-utils@v1.2') _

pipeline {
    agent any
    
    options {
        timeout(time: 90, unit: 'MINUTES')
        buildDiscarder(logRotator(numToKeepStr: '30'))
        disableConcurrentBuilds()
        timestamps()
    }
    
    environment {
        MAVEN_OPTS = '-Xmx2048m -Xms512m'
        DOCKER_REGISTRY = 'registry.example.com'
        APP_NAME = 'sample-microservice'
        SONAR_CREDS = credentials('sonarqube-token')
        SLACK_CHANNEL = '#ci-notifications'
    }
    
    stages {
        stage('Checkout & Setup') {
            steps {
                checkout scm
                script {
                    env.GIT_COMMIT_SHORT = sh(returnStdout: true, script: 'git rev-parse --short HEAD').trim()
                    env.BUILD_VERSION = "1.5.${env.BUILD_NUMBER}-${env.GIT_COMMIT_SHORT}"
                }
            }
        }
        
        stage('Build & Test') {
            agent {
                docker {
                    image 'maven:3.8-openjdk-17'
                    args '-v $HOME/.m2:/root/.m2'
                }
            }
            steps {
                retry(2) {
                    sh '''
                        mvn clean compile -DskipTests
                        mvn test -Dmaven.test.failure.ignore=false
                    '''
                }
            }
            post {
                always {
                    junit testResults: '**/target/surefire-reports/*.xml', allowEmptyResults: true
                }
            }
        }
        
        stage('Parallel Analysis & Packaging') {
            parallel {
                stage('Code Quality Analysis') {
                    when {
                        anyOf {
                            branch 'main'
                            branch 'develop'
                            changeRequest target: 'main'
                        }
                    }
                    steps {
                        timeout(time: 20, unit: 'MINUTES') {
                            withCredentials([string(credentialsId: 'sonarqube-token', variable: 'SONAR_TOKEN')]) {
                                sh '''
                                    mvn sonar:sonar \
                                      -Dsonar.host.url=https://sonar.example.com \
                                      -Dsonar.login=${SONAR_TOKEN} \
                                      -Dsonar.projectKey=sample-microservice
                                '''
                            }
                        }
                    }
                }
                
                stage('Security Scan') {
                    steps {
                        sh 'mvn dependency-check:check -DfailBuildOnCVSS=7'
                    }
                    post {
                        always {
                            publishHTML([
                                reportDir: 'target/dependency-check-report',
                                reportFiles: 'dependency-check-report.html',
                                reportName: 'Security Scan Report'
                            ])
                        }
                    }
                }
                
                stage('Package Application') {
                    steps {
                        sh 'mvn package -DskipTests'
                        archiveArtifacts artifacts: 'target/*.jar,target/*.war', fingerprint: true
                    }
                }
            }
        }
        
        stage('Docker Build & Push') {
            when {
                anyOf {
                    branch 'main'
                    branch 'develop'
                    branch pattern: 'release/.*', comparator: 'REGEXP'
                }
            }
            environment {
                DOCKER_CREDS = credentials('docker-registry-credentials')
            }
            steps {
                script {
                    def imageName = "${DOCKER_REGISTRY}/${APP_NAME}:${BUILD_VERSION}"
                    def latestTag = "${DOCKER_REGISTRY}/${APP_NAME}:latest"
                    
                    retry(3) {
                        sh '''
                            docker build -t ''' + imageName + ''' \
                              --build-arg JAR_FILE=target/*.jar \
                              --build-arg VERSION=''' + env.BUILD_VERSION + ''' .
                            
                            echo $DOCKER_CREDS_PSW | docker login ${DOCKER_REGISTRY} -u $DOCKER_CREDS_USR --password-stdin
                            
                            docker push ''' + imageName + '''
                        '''
                        
                        if (env.BRANCH_NAME == 'main') {
                            sh '''
                                docker tag ''' + imageName + ''' ''' + latestTag + '''
                                docker push ''' + latestTag + '''
                            '''
                        }
                    }
                }
            }
            post {
                always {
                    sh 'docker logout ${DOCKER_REGISTRY}'
                }
            }
        }
        
        stage('Deploy to Staging') {
            when {
                branch 'develop'
                environment name: 'DEPLOY_ENABLED', value: 'true'
            }
            steps {
                timeout(time: 10, unit: 'MINUTES') {
                    withCredentials([file(credentialsId: 'k8s-staging-kubeconfig', variable: 'KUBECONFIG')]) {
                        sh '''
                            kubectl set image deployment/${APP_NAME} \
                              ${APP_NAME}=${DOCKER_REGISTRY}/${APP_NAME}:${BUILD_VERSION} \
                              --namespace=staging
                            
                            kubectl rollout status deployment/${APP_NAME} --namespace=staging --timeout=5m
                        '''
                    }
                }
            }
        }
        
        stage('Integration Tests') {
            when {
                anyOf {
                    branch 'develop'
                    branch 'main'
                }
            }
            steps {
                script {
                    def stagingUrl = 'https://staging.example.com'
                    
                    retry(2) {
                        timeout(time: 15, unit: 'MINUTES') {
                            sh '''
                                mvn verify -Pintegration-tests \
                                  -Dtest.url=''' + stagingUrl + ''' \
                                  -DskipUnitTests=true
                            '''
                        }
                    }
                }
            }
            post {
                always {
                    junit testResults: '**/target/failsafe-reports/*.xml', allowEmptyResults: true
                }
            }
        }
    }
    
    post {
        always {
            cleanWs()
        }
        success {
            script {
                if (env.BRANCH_NAME == 'main' || env.BRANCH_NAME == 'develop') {
                    emailext(
                        subject: "✅ 빌드 성공: ${env.JOB_NAME} #${env.BUILD_NUMBER}",
                        body: """빌드가 성공했습니다.
                        
프로젝트: ${env.JOB_NAME}
빌드 번호: ${env.BUILD_NUMBER}
브랜치: ${env.BRANCH_NAME}
버전: ${env.BUILD_VERSION}

상세: ${env.BUILD_URL}""",
                        to: 'dev-team@example.com',
                        from: 'jenkins@example.com'
                    )
                    
                    slackSend(
                        channel: env.SLACK_CHANNEL,
                        color: 'good',
                        message: "✅ 빌드 성공: ${env.JOB_NAME} #${env.BUILD_NUMBER} (${env.BRANCH_NAME}) - ${env.BUILD_URL}"
                    )
                }
            }
        }
        failure {
            emailext(
                subject: "❌ 빌드 실패: ${env.JOB_NAME} #${env.BUILD_NUMBER}",
                body: """빌드가 실패했습니다.
                
프로젝트: ${env.JOB_NAME}
빌드 번호: ${env.BUILD_NUMBER}
브랜치: ${env.BRANCH_NAME}

로그 확인: ${env.BUILD_URL}console""",
                to: 'dev-team@example.com',
                from: 'jenkins@example.com',
                attachLog: true
            )
            
            slackSend(
                channel: env.SLACK_CHANNEL,
                color: 'danger',
                message: "❌ 빌드 실패: ${env.JOB_NAME} #${env.BUILD_NUMBER} (${env.BRANCH_NAME}) - ${env.BUILD_URL}"
            )
        }
        unstable {
            emailext(
                subject: "⚠️ 빌드 불안정: ${env.JOB_NAME} #${env.BUILD_NUMBER}",
                body: "빌드는 완료되었으나 테스트 실패가 있습니다.\n\n${env.BUILD_URL}",
                to: 'dev-team@example.com'
            )
        }
    }
}
