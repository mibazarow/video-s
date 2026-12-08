import os
import sys
from pathlib import Path

MODULE_DIR = "/Applications/DaVinci Resolve Studio.app/Contents/Resources/ResolvePython/lib/modules"
LIB_PATH = "/Applications/DaVinci Resolve Studio.app/Contents/Libraries/Fusion/fusionscript.so"


def probe_resolve(source, fps):
    try:
        sys.path.insert(0, MODULE_DIR)
        os.environ["RESOLVE_SCRIPT_LIB"] = LIB_PATH
        os.environ["RESOLVE_SCRIPT_API"] = MODULE_DIR
        import DaVinciResolveScript
        resolve = DaVinciResolveScript.scriptapp("Resolve")
        if resolve is None:
            return False, "Resolve not running or external scripting disabled"
        pm = resolve.GetProjectManager()
        if pm is None:
            return False, "GetProjectManager returned None"
        name = Path(source).stem
        project = pm.GetCurrentProject()
        if project is not None and project.GetName() == name:
            pass
        else:
            project = pm.LoadProject(name)
            if project is None:
                project = pm.CreateProject(name)
        if project is None:
            return False, f"could not get or create project {name}"
        project.SetSetting("timelineFrameRate", str(fps))
        actual = project.GetSetting("timelineFrameRate")
        if abs(float(actual) - float(fps)) > 0.01:
            return False, f"timelineFrameRate mismatch: set {fps}, got {actual}"
        return True, f"project={project.GetName()} fps={actual}"
    except Exception as e:
        return False, f"{type(e).__name__}: {e}"
