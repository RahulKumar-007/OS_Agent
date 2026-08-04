"""
Test Suite: File Search Capability
Tests search_files tool with real Desktop data
"""

import asyncio
import sys
import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from tools.file_tools import SearchFilesTool


import tempfile

class TestFileSearch:
    def __init__(self):
        self.tool = SearchFilesTool()
        desktop = os.path.expanduser("~/Desktop")
        if os.path.exists(desktop) and os.path.exists(os.path.join(desktop, "Offer_Letter.pdf")):
            self.test_base = desktop
            self._temp = None
        else:
            self._temp = tempfile.TemporaryDirectory()
            self.test_base = self._temp.name
            
            # Populate fixture
            os.makedirs(os.path.join(self.test_base, "Pic"), exist_ok=True)
            os.makedirs(os.path.join(self.test_base, "SSC_CGL", "Books", "Pinnacle"), exist_ok=True)
            
            with open(os.path.join(self.test_base, "Offer_Letter.pdf"), "w") as f:
                f.write("PDF")
            with open(os.path.join(self.test_base, "week_01.pdf"), "w") as f:
                f.write("PDF")
            with open(os.path.join(self.test_base, "Pic", "photo.jpg"), "w") as f:
                f.write("JPG")
            with open(os.path.join(self.test_base, "SSC_CGL", "Books", "Pinnacle", "Pinnacle_Book.pdf"), "w") as f:
                f.write("PDF")

        self.passed = 0
        self.failed = 0
        self.tests = []
    
    async def test_search_pdf_files(self):
        """Test: Search all PDF files on Desktop"""
        result = await self.tool.execute({
            'path': self.test_base,
            'pattern': '**/*.pdf'
        })
        
        expected_files = [
            'Offer_Letter.pdf',
            'Code_2_decode.pdf',
            'Week 01 Lecture Material.pdf',
            'Blackbook 2026 Complete Book_print.pdf'
        ]
        
        found_names = [item['name'] for item in result.data] if result.data else []
        
        # Check if we found PDF files
        assert result.success, "Search should succeed"
        assert len(result.data) > 0, "Should find at least one PDF"
        
        # Verify some expected files exist
        matches = sum(1 for expected in expected_files if expected in found_names)
        assert matches > 0, f"Should find at least one expected PDF, found: {found_names[:5]}"
        
        return {
            'test': 'Search PDF Files',
            'status': 'PASS',
            'found': len(result.data),
            'sample': found_names[:3]
        }
    
    async def test_search_with_keyword(self):
        """Test: Search files with 'week' keyword (case-insensitive)"""
        result = await self.tool.execute({
            'path': self.test_base,
            'pattern': '**/*week*.pdf'
        })
        
        assert result.success, "Search should succeed"
        
        found_names = [item['name'] for item in result.data] if result.data else []
        
        # Should find NPTEL week files
        week_files = [name for name in found_names if 'week' in name.lower()]
        assert len(week_files) > 0, "Should find files with 'week' in name"
        
        return {
            'test': 'Search with Keyword (week)',
            'status': 'PASS',
            'found': len(week_files),
            'sample': week_files[:3]
        }
    
    async def test_search_nested_directories(self):
        """Test: Search in nested SSC_CGL directory"""
        result = await self.tool.execute({
            'path': os.path.join(self.test_base, 'SSC_CGL'),
            'pattern': '**/*.pdf'
        })
        
        assert result.success, "Search should succeed"
        assert len(result.data) > 0, "Should find PDFs in SSC_CGL subdirectories"
        
        found_names = [item['name'] for item in result.data]
        
        # Should find books in nested directories
        nested_files = [name for name in found_names if 'Pinnacle' in name or 'FATMAN' in name or 'Parmar' in name]
        assert len(nested_files) > 0, "Should find PDFs in nested book directories"
        
        return {
            'test': 'Search Nested Directories',
            'status': 'PASS',
            'found': len(result.data),
            'nested_found': len(nested_files)
        }
    
    async def test_search_image_files(self):
        """Test: Search for image files (jpg, jpeg, png)"""
        result = await self.tool.execute({
            'path': os.path.join(self.test_base, 'Pic'),
            'pattern': '**/*.{jpg,jpeg,png}'
        })
        
        # Note: glob doesn't support {jpg,jpeg} syntax, so let's search separately
        result1 = await self.tool.execute({
            'path': os.path.join(self.test_base, 'Pic'),
            'pattern': '*.jpg'
        })
        
        result2 = await self.tool.execute({
            'path': os.path.join(self.test_base, 'Pic'),
            'pattern': '*.jpeg'
        })
        
        result3 = await self.tool.execute({
            'path': os.path.join(self.test_base, 'Pic'),
            'pattern': '*.png'
        })
        
        total_images = len(result1.data or []) + len(result2.data or []) + len(result3.data or [])
        
        assert total_images > 0, "Should find image files in Pic directory"
        
        return {
            'test': 'Search Image Files',
            'status': 'PASS',
            'jpg': len(result1.data or []),
            'jpeg': len(result2.data or []),
            'png': len(result3.data or []),
            'total': total_images
        }
    
    async def test_search_nonexistent_pattern(self):
        """Test: Search with pattern that matches nothing"""
        result = await self.tool.execute({
            'path': self.test_base,
            'pattern': '**/*.xyz123notexist'
        })
        
        assert result.success, "Search should succeed even with no matches"
        assert len(result.data) == 0, "Should return empty list for no matches"
        
        return {
            'test': 'Search Non-existent Pattern',
            'status': 'PASS',
            'message': 'Correctly returns empty for non-matching pattern'
        }
    
    async def run_all(self):
        """Run all tests"""
        print("=" * 80)
        print("FILE SEARCH CAPABILITY TESTS")
        print("=" * 80)
        print(f"Test Base: {self.test_base}")
        print()
        
        tests = [
            self.test_search_pdf_files,
            self.test_search_with_keyword,
            self.test_search_nested_directories,
            self.test_search_image_files,
            self.test_search_nonexistent_pattern,
        ]
        
        results = []
        for test_func in tests:
            try:
                result = await test_func()
                results.append(result)
                self.passed += 1
                print(f"✅ {result['test']}: {result.get('found', 'N/A')} items")
                if 'sample' in result:
                    print(f"   Sample: {result['sample']}")
            except AssertionError as e:
                results.append({
                    'test': test_func.__doc__.split(':')[1].strip(),
                    'status': 'FAIL',
                    'error': str(e)
                })
                self.failed += 1
                print(f"❌ {test_func.__doc__}: {e}")
            except Exception as e:
                results.append({
                    'test': test_func.__doc__.split(':')[1].strip(),
                    'status': 'ERROR',
                    'error': str(e)
                })
                self.failed += 1
                print(f"💥 {test_func.__doc__}: {e}")
        
        print()
        print("=" * 80)
        print(f"Results: {self.passed} passed, {self.failed} failed")
        print("=" * 80)
        
        return {
            'suite': 'File Search',
            'passed': self.passed,
            'failed': self.failed,
            'results': results
        }


if __name__ == "__main__":
    tester = TestFileSearch()
    result = asyncio.run(tester.run_all())
    sys.exit(0 if result['failed'] == 0 else 1)
