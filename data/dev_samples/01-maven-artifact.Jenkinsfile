pipeline {
    agent any
    
    tools {
        maven 'Maven 3.8.6'
        jdk 'JDK 17'
    }
    
    options {
        buildDiscarder(logRotator(numToKeepStr: '10'))
        timestamps()
    }
    
    stages {
        stage('Checkout') {
            steps {
                checkout scm
                echo 'Source code checked out successfully'
            }
        }
        
        stage('Build') {
            steps {
                echo 'Building the application with Maven...'
                sh '''
                    mvn clean compile -DskipTests=true
                '''
            }
        }
        
        stage('Test and Package') {
            steps {
                echo 'Running tests and packaging...'
                sh '''
                    mvn test package
                '''
                
                junit '**/target/surefire-reports/*.xml'
                
                archiveArtifacts artifacts: '**/target/*.jar', fingerprint: true, allowEmptyArchive: false
                archiveArtifacts artifacts: '**/target/*.war', fingerprint: true, allowEmptyArchive: true
            }
        }
    }
    
    post {
        success {
            echo 'Pipeline completed successfully!'
        }
        failure {
            echo 'Pipeline failed. Please check the logs.'
        }
        cleanup {
            cleanWs()
        }
    }
}
