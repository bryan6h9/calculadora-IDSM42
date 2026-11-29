from datetime import datetime
import time

def main():
    try:
        while True:
            # Se utiliza end="" para mantener el cursor en la misma línea
            print(f"\rHora actual: {datetime.now():%H:%M:%S}", end="", flush=True)
            time.sleep(1)
    except KeyboardInterrupt:
        print("\nReloj detenido.")

if __name__ == "__main__":
    main()
