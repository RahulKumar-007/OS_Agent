#!/bin/bash
# Quick test runner for transcript search

echo "🔍 Checking if backend is running..."

if ! curl -s http://localhost:8000/health > /dev/null 2>&1; then
    echo "❌ Backend is not running on port 8000"
    echo ""
    echo "Please start the backend first:"
    echo "  cd backend"
    echo "  python main.py"
    echo ""
    echo "Then run this script again."
    exit 1
fi

echo "✅ Backend is running"
echo ""
echo "🧪 Running transcript search test..."
echo ""

cd backend && venv/bin/python test_transcript_search.py

echo ""
echo "📊 Test complete. Check output above for details."
