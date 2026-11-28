#!/bin/bash
# Simple setup script using UV

# Check if UV is installed
if ! command -v uv &> /dev/null; then
    echo "UV not found. Installing UV..."
    curl -LsSf https://astral.sh/uv/install.sh | sh
    
    # Check if installation was successful
    if ! command -v uv &> /dev/null; then
        echo "Failed to install UV. Please install manually from https://github.com/astral-sh/uv"
        exit 1
    fi
fi

echo "Setting up project environment..."

# Install Python 3.11 if needed
echo "Checking/installing Python 3.11..."
uv python install 3.11 --quiet

# Create virtual environment with Python 3.11
echo "Creating virtual environment with Python 3.11..."
uv venv --python 3.11

# Activate virtual environment
source .venv/bin/activate

# Install dependencies directly from project configuration
uv pip install -e .

# Create a .env file from the sample if it doesn't exist
if [ ! -f .env ]; then
    echo "Creating .env from env.sample..."
    cp env.sample .env
    echo "IMPORTANT: Edit .env with live credentials, or run with ATS_MCP_DEMO=1."
fi

echo "Setup complete."
echo "Demo (no credentials): ATS_MCP_DEMO=1 uv run particular-audience-ats-mcp"
echo "Live:                  uv run particular-audience-ats-mcp" 