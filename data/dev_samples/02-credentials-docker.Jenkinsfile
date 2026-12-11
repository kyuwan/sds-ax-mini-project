@Library('shared-pipeline-lib@v1.2') _

pipeline {
    agent any
    
    environment {
        DOCKER_REGISTRY = 'registry.internal.company.com'
        IMAGE_NAME = 'sample-app'
        BUILD_VERSION = "${env.BUILD_NUMBER}"
        REGISTRY_CREDS = credentials('docker-registry-credentials')
    }
    
    options {
        buildDiscarder(logRotator(numToKeepStr: '10'))
        timestamps()
        timeout(time: 30, unit: 'MINUTES')
    }
    
    stages {
        stage('Checkout') {
            steps {
                checkout scm
                script {
                    env.GIT_COMMIT_SHORT = sh(
                        script: "git rev-parse --short HEAD",
                        returnStdout: true
                    ).trim()
                }
            }
        }
        
        stage('Build Application') {
            steps {
                sh '''
                    echo "Building application..."
                    mvn clean package -DskipTests
                '''
            }
        }
        
        stage('Run Tests') {
            steps {
                sh '''
                    echo "Running unit tests..."
                    mvn test
                '''
            }
            post {
                always {
                    junit '**/target/surefire-reports/*.xml'
                }
            }
        }
        
        stage('Build Docker Image') {
            steps {
                script {
                    echo "Building Docker image: ${DOCKER_REGISTRY}/${IMAGE_NAME}:${BUILD_VERSION}"
                    sh '''
                        docker build \
                            -t ${DOCKER_REGISTRY}/${IMAGE_NAME}:${BUILD_VERSION} \
                            -t ${DOCKER_REGISTRY}/${IMAGE_NAME}:${GIT_COMMIT_SHORT} \
                            -t ${DOCKER_REGISTRY}/${IMAGE_NAME}:latest \
                            -f Dockerfile .
                    '''
                }
            }
        }
        
        stage('Push to Registry') {
            steps {
                withCredentials([usernamePassword(
                    credentialsId: 'docker-registry-credentials',
                    usernameVariable: 'REGISTRY_USER',
                    passwordVariable: 'REGISTRY_PASS'
                )]) {
                    sh '''
                        echo "Logging in to Docker registry..."
                        echo "${REGISTRY_PASS}" | docker login ${DOCKER_REGISTRY} \
                            -u "${REGISTRY_USER}" --password-stdin
                        
                        echo "Pushing images to registry..."
                        docker push ${DOCKER_REGISTRY}/${IMAGE_NAME}:${BUILD_VERSION}
                        docker push ${DOCKER_REGISTRY}/${IMAGE_NAME}:${GIT_COMMIT_SHORT}
                        docker push ${DOCKER_REGISTRY}/${IMAGE_NAME}:latest
                        
                        docker logout ${DOCKER_REGISTRY}
                    '''
                }
            }
        }
        
        stage('Cleanup') {
            steps {
                sh '''
                    echo "Cleaning up local Docker images..."
                    docker rmi ${DOCKER_REGISTRY}/${IMAGE_NAME}:${BUILD_VERSION} || true
                    docker rmi ${DOCKER_REGISTRY}/${IMAGE_NAME}:${GIT_COMMIT_SHORT} || true
                '''
            }
        }
    }
    
    post {
        success {
            echo "Pipeline completed successfully!"
            echo "Image pushed: ${DOCKER_REGISTRY}/${IMAGE_NAME}:${BUILD_VERSION}"
        }
        failure {
            echo "Pipeline failed. Please check the logs."
        }
        always {
            cleanWs()
        }
    }
}
