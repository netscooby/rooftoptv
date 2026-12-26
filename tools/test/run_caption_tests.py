"""Compile production caption selection with minimal Media3 fixtures; no Android device."""
from pathlib import Path
import os
import shutil
import subprocess

root = Path(__file__).resolve().parents[2]
cache = Path(os.environ.get('GRADLE_USER_HOME', root/'tools/test/.work/gradle'))/'caches/modules-2/files-2.1'
jars = list((cache/'org.jetbrains.kotlin').rglob('*.jar')) + list((cache/'org.jetbrains.intellij.deps').rglob('*.jar')) + list((cache/'org.jetbrains/annotations').rglob('*.jar'))
stdlib = next(p for p in jars if p.name == 'kotlin-stdlib-1.9.24.jar')
classpath = os.pathsep.join(map(str, jars))
work = root/'tools/test/.work/caption-jvm'
work.mkdir(parents=True,exist_ok=True)
out = work/'captions.jar'
java = shutil.which('java')
subprocess.run([java, '-cp', classpath, 'org.jetbrains.kotlin.cli.jvm.K2JVMCompiler', '-no-stdlib', '-no-reflect',
                '-classpath', classpath, '-d', str(out),
                str(root/'android/app/src/main/java/com/netscooby/rooftoptv/CaptionTracks.kt'),
                *[str(root/'tools/test/android-playback'/name) for name in ('OptIn.kt','UnstableApi.kt')],
                *map(str, sorted((root/'tools/test/android-captions').glob('*.kt')))], check=True)
subprocess.run([java, '-cp', str(out) + os.pathsep + str(stdlib), 'com.netscooby.rooftoptv.CaptionTracksTestKt'], check=True)
