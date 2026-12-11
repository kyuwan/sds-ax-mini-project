pipeline {
    agent {
        kubernetes {
            yaml '''
apiVersion: v1
kind: Pod
spec:
  containers:
  - name: maven
    image: maven:3.8-openjdk-11
    command: ['cat']
    tty: true
  - name: docker
    image: docker:20.10
    command: ['cat']
    tty: true
    volumeMounts:
    - name: docker-sock
      mountPath: /var/run/docker.sock
  volumes:
  - name: docker-sock
    hostPath:
      path: /var/run/docker.sock
'''
        }
    }
    
    options {
        timestamps()
        timeout(time: 1, unit: 'HOURS')
        buildDiscarder(logRotator(numToKeepStr: '10'))
    }
    
    environment {
        APP_NAME = 'payment-service'
        DOCKER_REGISTRY = 'registry.example.com'
        SONAR_CREDS = credentials('sonarqube-token')
        DEPLOY_CREDS = credentials('k8s-deploy-credentials')
    }
    
    stages {
        stage('Checkout') {
            steps {
                checkout scm
                script {
                    env.GIT_COMMIT_SHORT = sh(returnStdout: true, script: 'git rev-parse --short HEAD').trim()
                    env.BUILD_TAG = "${env.BUILD_NUMBER}-${env.GIT_COMMIT_SHORT}"
                }
            }
        }
        
        stage('Build') {
            steps {
                container('maven') {
                    sh '''
                        mvn clean package -DskipTests
                        echo "Build completed: ${BUILD_TAG}"
                    '''
                }
            }
        }
        
        stage('Unit Tests') {
            steps {
                container('maven') {
                    sh 'mvn test'
                }
            }
            post {
                always {
                    junit 'target/surefire-reports/*.xml'
                }
            }
        }
        
        stage('Code Quality') {
            steps {
                container('maven') {
                    withCredentials([string(credentialsId: 'sonarqube-token', variable: 'SONAR_TOKEN')]) {
                        sh '''
                            mvn sonar:sonar \
                              -Dsonar.host.url=https://sonar.example.com \
                              -Dsonar.login=${SONAR_TOKEN} \
                              -Dsonar.projectKey=${APP_NAME}
                        '''
                    }
                }
            }
        }
        
        stage('Build Docker Image') {
            steps {
                container('docker') {
                    script {
                        sh '''
                            docker build -t ${DOCKER_REGISTRY}/${APP_NAME}:${BUILD_TAG} .
                            docker tag ${DOCKER_REGISTRY}/${APP_NAME}:${BUILD_TAG} ${DOCKER_REGISTRY}/${APP_NAME}:latest
                        '''
                    }
                }
            }
        }
        
        stage('Push Image') {
            steps {
                container('docker') {
                    withCredentials([usernamePassword(credentialsId: 'docker-registry-creds', usernameVariable: 'REGISTRY_USER', passwordVariable: 'REGISTRY_PASS')]) {
                        sh '''
                            echo "${REGISTRY_PASS}" | docker login ${DOCKER_REGISTRY} -u "${REGISTRY_USER}" --password-stdin
                            docker push ${DOCKER_REGISTRY}/${APP_NAME}:${BUILD_TAG}
                            docker push ${DOCKER_REGISTRY}/${APP_NAME}:latest
                        '''
                    }
                }
            }
        }
        
        stage('Deploy to Staging') {
            steps {
                container('maven') {
                    withCredentials([file(credentialsId: 'k8s-staging-kubeconfig', variable: 'KUBECONFIG')]) {
                        sh '''
                            kubectl --kubeconfig=${KUBECONFIG} set image deployment/${APP_NAME} ${APP_NAME}=${DOCKER_REGISTRY}/${APP_NAME}:${BUILD_TAG} -n staging
                            kubectl --kubeconfig=${KUBECONFIG} rollout status deployment/${APP_NAME} -n staging
                        '''
                    }
                }
            }
        }
        
        stage('Approval for Production') {
            steps {
                script {
                    milestone 1
                    input(
                        message: "Deploy ${APP_NAME}:${BUILD_TAG} to production?",
                        ok: 'Deploy',
                        submitter: 'admin,platform-team,release-manager'
                    )
                    milestone 2
                }
            }
        }
        
        stage('Deploy to Production') {
            steps {
                lock(resource: 'production-deployment', skipIfLocked: false) {
                    container('maven') {
                        withCredentials([file(credentialsId: 'k8s-prod-kubeconfig', variable: 'KUBECONFIG')]) {
                            sh '''
                                kubectl --kubeconfig=${KUBECONFIG} set image deployment/${APP_NAME} ${APP_NAME}=${DOCKER_REGISTRY}/${APP_NAME}:${BUILD_TAG} -n production
                                kubectl --kubeconfig=${KUBECONFIG} rollout status deployment/${APP_NAME} -n production --timeout=5m
                            '''
                        }
                    }
                }
            }
        }
    }
    
    post {
        success {
            echo "Deployment successful: ${APP_NAME}:${BUILD_TAG}"
        }
        failure {
            echo "Pipeline failed for ${APP_NAME}:${BUILD_TAG}"
        }
        always {
            cleanWs()
        }
    }
}
