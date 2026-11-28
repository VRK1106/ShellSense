import sys
import os
import runpy

# For local development: launch src/main.py with PYTHONPATH=src from any cwd
if __name__ == '__main__':
    repo_root = os.path.dirname(os.path.abspath(__file__))
    os.chdir(repo_root)
    src_path = os.path.join(repo_root, 'src')
    if src_path not in sys.path:
        sys.path.insert(0, src_path)

    existing_pythonpath = os.environ.get('PYTHONPATH')
    os.environ['PYTHONPATH'] = src_path if not existing_pythonpath else f"{src_path}{os.pathsep}{existing_pythonpath}"

    main_path = os.path.join(src_path, 'main.py')
    runpy.run_path(main_path, run_name='__main__')
