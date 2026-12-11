@Library('shared-pipeline-utils@v1.2') _

pipeline {
    agent {
        label 'docker'
    }
    
    options {
        timestamps()
        timeout(time: 1, unit: 'HOURS')
        buildDiscarder(logRotator(numToKeepStr: '30'))
        disableConcurrentBuilds()
    }
    
    environment {
        GRADLE_USER_HOME = "${WORKSPACE}/.gradle"
        PROJECT_NAME = 'sample-gradle-app'
        DOCKER_REGISTRY = 'registry.example.com'
        SLACK_CHANNEL = '#build-notifications'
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
        
        stage('Build with Gradle') {
            steps {
                script {
                    cache(path: "${GRADLE_USER_HOME}/caches", key: "gradle-cache-${env.JOB_NAME}-${hashFiles('**/build.gradle')}") {
                        cache(path: "${GRADLE_USER_HOME}/wrapper", key: "gradle-wrapper-${hashFiles('**/gradle-wrapper.properties')}") {
                            sh './gradlew clean build -x test --no-daemon --build-cache'
                        }
                    }
                }
            }
        }
        
        stage('Unit Tests') {
            steps {
                retry(2) {
                    timeout(time: 20, unit: 'MINUTES') {
                        sh './gradlew test --no-daemon'
                    }
                }
            }
            post {
                always {
                    junit '**/build/test-results/test/*.xml'
                    publishHTML([
                        allowMissing: false,
                        alwaysLinkToLastBuild: true,
                        keepAll: true,
                        reportDir: 'build/reports/tests/test',
                        reportFiles: 'index.html',
                        reportName: 'Test Report'
                    ])
                }
            }
        }
        
        stage('Code Quality') {
            when {
                anyOf {
                    branch 'main'
                    branch 'release/*'
                }
            }
            steps {
                timeout(time: 10, unit: 'MINUTES') {
                    sh './gradlew sonarqube -Dsonar.host.url=http://sonar.example.com --no-daemon'
                }
            }
        }
        
        stage('Build Docker Image') {
            when {
                anyOf {
                    branch 'main'
                    branch 'release/*'
                }
            }
            steps {
                script {
                    def imageTag = "${env.BRANCH_NAME}-${env.GIT_COMMIT_SHORT}-${env.BUILD_NUMBER}"
                    docker.build("${DOCKER_REGISTRY}/${PROJECT_NAME}:${imageTag}")
                }
            }
        }
        
        stage('Integration Tests') {
            when {
                branch 'main'
            }
            steps {
                retry(3) {
                    timeout(time: 15, unit: 'MINUTES') {
                        sh './gradlew integrationTest --no-daemon'
                    }
                }
            }
        }
        
        stage('Push Docker Image') {
            when {
                anyOf {
                    branch 'main'
                    branch 'release/*'
                }
            }
            steps {
                script {
                    def imageTag = "${env.BRANCH_NAME}-${env.GIT_COMMIT_SHORT}-${env.BUILD_NUMBER}"
                    docker.withRegistry("https://${DOCKER_REGISTRY}", 'docker-registry-credentials') {
                        docker.image("${DOCKER_REGISTRY}/${PROJECT_NAME}:${imageTag}").push()
                        if (env.BRANCH_NAME == 'main') {
                            docker.image("${DOCKER_REGISTRY}/${PROJECT_NAME}:${imageTag}").push('latest')
                        }
                    }
                }
            }
        }
        
        stage('Deploy to Staging') {
            when {
                branch 'main'
                environment name: 'DEPLOY_ENABLED', value: 'true'
            }
            steps {
                timeout(time: 10, unit: 'MINUTES') {
                    withCredentials([string(credentialsId: 'k8s-staging-token', variable: 'K8S_TOKEN')]) {
                        sh '''
                            kubectl set image deployment/${PROJECT_NAME} \
                                ${PROJECT_NAME}=${DOCKER_REGISTRY}/${PROJECT_NAME}:${BRANCH_NAME}-${GIT_COMMIT_SHORT}-${BUILD_NUMBER} \
                                --namespace=staging
                        '''
                    }
                }
            }
        }
        
        stage('Deploy to Production') {
            when {
                branch 'release/*'
                environment name: 'DEPLOY_ENABLED', value: 'true'
            }
            steps {
                timeout(time: 5, unit: 'MINUTES') {
                    input message: 'Deploy to Production?', ok: 'Deploy'
                }
                timeout(time: 15, unit: 'MINUTES') {
                    withCredentials([string(credentialsId: 'k8s-production-token', variable: 'K8S_TOKEN')]) {
                        sh '''
                            kubectl set image deployment/${PROJECT_NAME} \
                                ${PROJECT_NAME}=${DOCKER_REGISTRY}/${PROJECT_NAME}:${BRANCH_NAME}-${GIT_COMMIT_SHORT}-${BUILD_NUMBER} \
                                --namespace=production
                        '''
                    }
                }
            }
        }
    }
    
    post {
        success {
            script {
                if (env.BRANCH_NAME == 'main' || env.BRANCH_NAME.startsWith('release/')) {
                    slackSend(
                        channel: SLACK_CHANNEL,
                        color: 'good',
                        message: "Build Success: ${env.JOB_NAME} #${env.BUILD_NUMBER} (<${env.BUILD_URL}|Open>)"
                    )
                }
            }
        }
        failure {
            slackSend(
                channel: SLACK_CHANNEL,
                color: 'danger',
                message: "Build Failed: ${env.JOB_NAME} #${env.BUILD_NUMBER} (<${env.BUILD_URL}|Open>)"
            )
        }
        cleanup {
            cleanWs()
        }
    }
}
