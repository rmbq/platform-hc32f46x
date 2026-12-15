import sys
from os.path import join

from SCons.Script import (
    COMMAND_LINE_TARGETS,
    AlwaysBuild,
    Builder,
    Default,
    DefaultEnvironment,
)


# resolve environment
env = DefaultEnvironment()
board = env.BoardConfig()
platform = env.PioPlatform()


# use arm-none-eabi-* binaries
env.Replace(
    AR="arm-none-eabi-gcc-ar",
    AS="arm-none-eabi-as",
    CC="arm-none-eabi-gcc",
    CXX="arm-none-eabi-g++",
    GDB="arm-none-eabi-gdb",
    OBJCOPY="arm-none-eabi-objcopy",
    RANLIB="arm-none-eabi-ranlib",
    SIZETOOL="arm-none-eabi-size",

    ARFLAGS=["rc"],
    
    SIZECHECKCMD="$SIZETOOL -A -d $SOURCES",
    SIZEPRINTCMD="$SIZETOOL -B -d $SOURCES",
    
    # note: size regexprs are defined in framework build, as they
    # depend on the linker script used

    PROGSUFFIX=".elf"
)

# configure builder
env.Append(
    BUILDERS=dict(
        ElfToBin=Builder(
            action=env.VerboseAction(" ".join([
                "$OBJCOPY",
                "-O",
                "binary",
                "$SOURCES",
                "$TARGET"
            ]), "Building $TARGET"),
            suffix=".bin"
        )
    ),

    LINKFLAGS=[
        # don't care about RWX sections, we're running from flash anyway
        "-Wl,--no-warn-rwx-segment",
    ],
)


# Allow user to override via pre:script
if env.get("PROGNAME", "program") == "program":
    env.Replace(PROGNAME="firmware")

if not env.get("PIOFRAMEWORK"):
    sys.stderr.write("Error: PIOFRAMEWORK is not defined")
    env.Exit(1)


#
# Target: Build executable and linkable firmware
#
target_elf = None
if "nobuild" in COMMAND_LINE_TARGETS:
    target_elf = join("$BUILD_DIR", "${PROGNAME}.elf")
    target_firm = join("$BUILD_DIR", "${PROGNAME}.bin")
else:
    target_elf = env.BuildProgram()
    target_firm = env.ElfToBin(join("$BUILD_DIR", "${PROGNAME}"), target_elf)
    #env.Depends(target_firm, "checkprogsize") #todo checkprogsize

AlwaysBuild(env.Alias("nobuild", target_firm))
target_buildprog = env.Alias("buildprog", target_firm, target_firm)


#
# Target: Print binary size
#
target_size = env.AddPlatformTarget(
    "size",
    target_elf,
    env.VerboseAction("$SIZEPRINTCMD", "Calculating size $SOURCE"),
    "Program Size",
    "Calculate program size",
)


#
# Target: Upload by default .bin file
#

upload_protocol = env.subst("$UPLOAD_PROTOCOL")
debug_tools = board.get("debug.tools", {})
upload_actions = []

if upload_protocol in debug_tools:
    # upload using pyOCD
    pyocd_target = board.get("debug.pyocd_target")
    assert pyocd_target, (
        f"Missed pyOCD target for upload to {board.id}"
    )

    offset_address = board.get("upload.offset_address", 0)
    if isinstance(offset_address, str):
        offset_address = int(offset_address, 16) if offset_address.startswith("0x") else int(offset_address)

    maximum_size = board.get("upload.maximum_size", 262144)
    if isinstance(maximum_size, str):
        maximum_size = int(maximum_size, 0)

    assert isinstance(offset_address, int)
    assert isinstance(maximum_size, int)

    # the framework build script rewrites upload.maximum_size to the usable
    # size (flash end - offset), so the image ends at offset + maximum_size.
    # choose the pyOCD target from that end address, not from the usable size:
    # an image linked at 0x6000 with 240K usable still needs the 512K target.
    # if the flash end is > 256K, pyocd_target should be 'hc32f460xe'
    # for <= 256K, pyocd_target should be 'hc32f460xc'
    # above 512K, there is no target available
    flash_end = offset_address + maximum_size
    if flash_end > (512 * 1024):
        # flash size > 512K
        raise ValueError(f"Flash end 0x{flash_end:x} is beyond the end of any HC32F460 target!")
    elif flash_end > (256 * 1024):
        # 256K < flash size <= 512K
        expected_pyocd_target = "hc32f460xe"
    else:
        # flash size <= 256K
        expected_pyocd_target = "hc32f460xc"

    # only ever upgrade xc -> xe: the 512K target also covers 256K images, so
    # an explicit 'hc32f460xe' (e.g. for a 512K part) is kept as configured.
    if pyocd_target != expected_pyocd_target and not (pyocd_target == "hc32f460xe" and expected_pyocd_target == "hc32f460xc"):
        sys.stderr.write(
            f"Warning: pyOCD target '{pyocd_target}' does not cover flash up to 0x{flash_end:x}. Updating to '{expected_pyocd_target}'\n"
        )
        pyocd_target = expected_pyocd_target
    
    # get pyocd tool path
    pyocd_path = join(platform.get_package_dir("tool-pyocd"), "pyocd.py")

    # build upload command
    pyocd_load_cmd = " ".join([
        "$PYTHONEXE", pyocd_path,
        "load",
        "--no-wait",
        "--target", pyocd_target,
        "--base-address", f"0x{offset_address:x}",
        "$SOURCE"  
    ])

    upload_actions = [
        env.VerboseAction(pyocd_load_cmd, "Uploading $SOURCE")
    ]
elif upload_protocol == "custom":
    # custom upload tool
    upload_actions = [env.VerboseAction("$UPLOADCMD", "Uploading $SOURCE")]
elif upload_protocol == "":
    # ignore if no upload protocol was defined
    pass
else:
    sys.stderr.write(f"Warning! Unknown upload protocol '{upload_protocol}'!\n")

AlwaysBuild(env.Alias("upload", target_firm, upload_actions))


#
# Setup default targets
#
Default([target_buildprog, target_size])
