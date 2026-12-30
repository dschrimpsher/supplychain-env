from importlib import import_module
from importlib.metadata import version


def main():
    import_module("SupplyNetPy")
    print(f"SupplyNetPy {version('supplynetpy')} imported successfully.")


if __name__ == "__main__":
    main()
