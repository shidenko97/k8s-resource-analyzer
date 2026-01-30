FROM python:3.12-slim

WORKDIR /app

# Install dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy the script
COPY k8s_resource_analyzer.py .

# Make script executable
RUN chmod +x k8s_resource_analyzer.py

# Run as non-root user
RUN useradd -m -u 1000 analyzer && chown -R analyzer:analyzer /app
USER analyzer

ENTRYPOINT ["python", "k8s_resource_analyzer.py"]