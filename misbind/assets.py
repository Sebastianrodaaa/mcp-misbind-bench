import argparse
import hashlib
from pathlib import Path
import shutil
import subprocess
import urllib.request

LLAMA_COMMIT = '9048bad8d6e3a0f9f1726e238e451181c7e02613'
MODELS = {
    'qwen2.5-1.5b-instruct': ('Qwen/Qwen2.5-1.5B-Instruct-GGUF',
        '91cad51170dc346986eccefdc2dd33a9da36ead9', 'qwen2.5-1.5b-instruct-q4_k_m.gguf',
        '6a1a2eb6d15622bf3c96857206351ba97e1af16c30d7a74ee38970e434e9407e', 'qwen1.5.gguf'),
    'qwen2.5-3b-instruct': ('Qwen/Qwen2.5-3B-Instruct-GGUF',
        '7dabda4d13d513e3e842b20f0d435c732f172cbe', 'qwen2.5-3b-instruct-q4_k_m.gguf',
        '626b4a6678b86442240e33df819e00132d3ba7dddfe1cdc4fbb18e0a9615c62d', 'qwen3.gguf'),
    'llama-3.2-3b-instruct': ('bartowski/Llama-3.2-3B-Instruct-GGUF',
        '5ab33fa94d1d04e903623ae72c95d1696f09f9e8', 'Llama-3.2-3B-Instruct-Q4_K_M.gguf',
        '6c1a2b41161032677be168d354123594c0e6e67d2b9227c84f296ad037c728ff', 'llama3.gguf')}


def sha256(path):
    digest = hashlib.sha256()
    with open(path, 'rb') as source:
        for block in iter(lambda: source.read(8 * 1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=['model', 'llama'])
    parser.add_argument('--models-dir', default='.model')
    parser.add_argument('--llama-dir', default='.model/llama.cpp')
    parser.add_argument('--server', default='.model/llama.cpp/build/bin/llama-server')
    parser.add_argument('--cmake', default='cmake')
    args = parser.parse_args()
    if args.action == 'model':
        directory = Path(args.models_dir)
        directory.mkdir(parents=True, exist_ok=True)
        for repo, revision, filename, expected, local in MODELS.values():
            path = directory / local
            if not path.exists():
                temporary = path.with_suffix('.part')
                urllib.request.urlretrieve(f'https://huggingface.co/{repo}/resolve/{revision}/{filename}', temporary)
                if sha256(temporary) != expected:
                    raise ValueError(f'checksum mismatch: {temporary}')
                temporary.replace(path)
            if sha256(path) != expected:
                raise ValueError(f'checksum mismatch: {path}')
            print(f'{path}: SHA256 OK')
    else:
        if Path(args.server).is_file():
            version = subprocess.run([args.server, '--version'], check=True, capture_output=True, text=True)
            version_text = version.stdout + version.stderr
            if LLAMA_COMMIT[:7] not in version_text:
                raise ValueError('existing llama-server does not report the pinned commit')
            print(version_text.strip())
            return
        directory = Path(args.llama_dir).resolve()
        directory.mkdir(parents=True, exist_ok=True)
        subprocess.run(['git', 'init', '-q', str(directory)], check=True)
        subprocess.run(['git', '-C', str(directory), 'fetch', '--depth', '1',
                        'https://github.com/ggml-org/llama.cpp', LLAMA_COMMIT], check=True)
        subprocess.run(['git', '-C', str(directory), 'checkout', '--detach', 'FETCH_HEAD'], check=True)
        cmake = shutil.which(args.cmake)
        if not cmake:
            raise RuntimeError('CMake missing; install it or set CMAKE=/path/to/cmake')
        subprocess.run([cmake, '-S', str(directory), '-B', str(directory / 'build'),
                        '-DGGML_CUDA=OFF', '-DLLAMA_BUILD_TESTS=OFF', '-DLLAMA_BUILD_EXAMPLES=OFF',
                        '-DLLAMA_BUILD_TOOLS=ON', '-DLLAMA_OPENSSL=OFF', '-DLLAMA_USE_PREBUILT_UI=OFF',
                        '-DLLAMA_BUILD_UI=OFF', '-DGGML_CCACHE=OFF'], check=True)
        subprocess.run([cmake, '--build', str(directory / 'build'), '--target', 'llama-server', '-j', '8'], check=True)


if __name__ == '__main__':
    main()
