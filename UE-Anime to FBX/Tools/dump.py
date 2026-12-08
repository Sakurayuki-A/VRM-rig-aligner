import sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from uasset import Package

path = sys.argv[1]
pkg = Package(path)
print("version: UE4=%d UE5=%d  flags=0x%08X" % (pkg.ver_ue4, pkg.ver_ue5, pkg.package_flags))
print("names: %d  imports: %d  exports: %d" % (len(pkg.names), len(pkg.imports), len(pkg.exports)))
print("\n--- exports ---")
for i, e in enumerate(pkg.exports):
    print("  [%d] %-40s class=%s size=%d off=%d" % (
        i + 1, e.name, pkg.export_class_name(e), e.serial_size, e.serial_offset))
print("\n--- imports ---")
for i, im in enumerate(pkg.imports):
    print("  [%d] %-40s class=%s pkg=%s" % (i + 1, im.name, im.class_name, im.package))

for e in pkg.exports:
    r = pkg.reader_for(e)
    print("\n=== properties: %s (%s) ===" % (e.name, pkg.export_class_name(e)))
    try:
        props = pkg.read_properties(r)
        for k, v in props.items():
            s = repr(v)
            if len(s) > 200:
                s = s[:200] + " ..."
            print("  %-34s = %s" % (k, s))
    except Exception as ex:
        print("  !! parse failed: %r  at offset=%d" % (ex, r.tell()))
