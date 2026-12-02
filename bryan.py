from datetime import datetime
from time import sleep

def main():
    try:
        while True:
            print(f"\r{datetime.now():%H:%M:%S}", end="", flush=True)
            sleep(1)
    except KeyboardInterrupt:
        print("\nReloj detenido.")

if __name__ == "__main__":
    main()
