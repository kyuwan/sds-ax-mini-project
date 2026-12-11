@Library('company-shared-library@main') _

pipeline {
    agent {
        label 'docker-agent'
    }
    
    options {
        timestamps()
        timeout(time: 1, unit: 'HOURS')
        buildDiscarder(logRotator(numToKeepStr: '10'))
    }
    
    environment {
        APP_NAME = 'sample-app'
        DOCKER_REGISTRY = 'registry.example.com'
        DEPLOY_ENV = 'staging'
        SLACK_CHANNEL = '#deployments'
    }
    
    stages {
        stage('Checkout') {
            steps {
                checkout scm
                script {
                    env.GIT_COMMIT_SHORT = sh(returnStdout: true, script: 'git rev-parse --short HEAD').trim()
                }
            }
        }
        
        stage('Build') {
            steps {
                script {
                    echo "Building ${APP_NAME} version ${GIT_COMMIT_SHORT}"
                    sh 'mvn clean package -DskipTests'
                }
            }
        }
        
        stage('Unit Tests') {
            steps {
                sh 'mvn test'
            }
            post {
                always {
                    junit 'target/surefire-reports/*.xml'
                }
            }
        }
        
        stage('Code Quality') {
            steps {
                script {
                    withCredentials([string(credentialsId: 'sonarqube-token', variable: 'SONAR_TOKEN')]) {
                        sh '''
                            mvn sonar:sonar \
                              -Dsonar.host.url=https://sonarqube.example.com \
                              -Dsonar.login=${SONAR_TOKEN}
                        '''
                    }
                }
            }
        }
        
        stage('Build Docker Image') {
            steps {
                script {
                    withCredentials([usernamePassword(credentialsId: 'docker-registry-creds', usernameVariable: 'DOCKER_USER', passwordVariable: 'DOCKER_PASS')]) {
                        sh '''
                            echo ${DOCKER_PASS} | docker login ${DOCKER_REGISTRY} -u ${DOCKER_USER} --password-stdin
                            docker build -t ${DOCKER_REGISTRY}/${APP_NAME}:${GIT_COMMIT_SHORT} .
                            docker push ${DOCKER_REGISTRY}/${APP_NAME}:${GIT_COMMIT_SHORT}
                        '''
                    }
                }
            }
        }
        
        stage('Deploy to Staging') {
            when {
                branch 'main'
            }
            steps {
                script {
                    deployApp(
                        appName: env.APP_NAME,
                        imageTag: env.GIT_COMMIT_SHORT,
                        environment: env.DEPLOY_ENV,
                        registry: env.DOCKER_REGISTRY
                    )
                }
            }
        }
        
        stage('Integration Tests') {
            when {
                branch 'main'
            }
            steps {
                sh 'npm install'
                sh 'npm run test:integration'
            }
        }
    }
    
    post {
        always {
            cleanWs()
        }
        success {
            script {
                emailext(
                    subject: "✅ Build Success: ${APP_NAME} #${BUILD_NUMBER}",
                    body: """Build succeeded for ${APP_NAME}
                    
                    Branch: ${GIT_BRANCH}
                    Commit: ${GIT_COMMIT_SHORT}
                    Build URL: ${BUILD_URL}
                    
                    Deployed to: ${DEPLOY_ENV}""",
                    to: 'team-a@example.com',
                    recipientProviders: [developers(), requestor()]
                )
                slackSend(
                    channel: env.SLACK_CHANNEL,
                    color: 'good',
                    message: "✅ ${APP_NAME} build #${BUILD_NUMBER} succeeded and deployed to ${DEPLOY_ENV}\nCommit: ${GIT_COMMIT_SHORT}\n${BUILD_URL}"
                )
            }
        }
        failure {
            script {
                emailext(
                    subject: "❌ Build Failed: ${APP_NAME} #${BUILD_NUMBER}",
                    body: """Build failed for ${APP_NAME}
                    
                    Branch: ${GIT_BRANCH}
                    Commit: ${GIT_COMMIT_SHORT}
                    Build URL: ${BUILD_URL}
                    
                    Please check the logs for details.""",
                    to: 'team-a@example.com',
                    recipientProviders: [developers(), requestor(), culprits()]
                )
                slackSend(
                    channel: env.SLACK_CHANNEL,
                    color: 'danger',
                    message: "❌ ${APP_NAME} build #${BUILD_NUMBER} failed\nCommit: ${GIT_COMMIT_SHORT}\n${BUILD_URL}"
                )
            }
        }
        unstable {
            emailext(
                subject: "⚠️ Build Unstable: ${APP_NAME} #${BUILD_NUMBER}",
                body: "Build unstable for ${APP_NAME}. Some tests may have failed.\n\nBuild URL: ${BUILD_URL}",
                to: 'team-a@example.com'
            )
        }
    }
}
