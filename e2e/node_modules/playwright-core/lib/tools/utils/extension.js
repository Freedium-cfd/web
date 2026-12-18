"use strict";
var __create = Object.create;
var __defProp = Object.defineProperty;
var __getOwnPropDesc = Object.getOwnPropertyDescriptor;
var __getOwnPropNames = Object.getOwnPropertyNames;
var __getProtoOf = Object.getPrototypeOf;
var __hasOwnProp = Object.prototype.hasOwnProperty;
var __export = (target, all) => {
  for (var name in all)
    __defProp(target, name, { get: all[name], enumerable: true });
};
var __copyProps = (to, from, except, desc) => {
  if (from && typeof from === "object" || typeof from === "function") {
    for (let key of __getOwnPropNames(from))
      if (!__hasOwnProp.call(to, key) && key !== except)
        __defProp(to, key, { get: () => from[key], enumerable: !(desc = __getOwnPropDesc(from, key)) || desc.enumerable });
  }
  return to;
};
var __toESM = (mod, isNodeMode, target) => (target = mod != null ? __create(__getProtoOf(mod)) : {}, __copyProps(
  // If the importer is in node compatibility mode or this is not an ESM
  // file that has been converted to a CommonJS file using a Babel-
  // compatible transform (i.e. "__esModule" has not been set), then set
  // "default" to the CommonJS "module.exports" for node compatibility.
  isNodeMode || !mod || !mod.__esModule ? __defProp(target, "default", { value: mod, enumerable: true }) : target,
  mod
));
var __toCommonJS = (mod) => __copyProps(__defProp({}, "__esModule", { value: true }), mod);
var extension_exports = {};
__export(extension_exports, {
  isExtensionInstalledInProfile: () => isExtensionInstalledInProfile,
  listBrowserProfiles: () => listBrowserProfiles,
  playwrightExtensionId: () => playwrightExtensionId,
  playwrightExtensionInstallUrl: () => playwrightExtensionInstallUrl
});
module.exports = __toCommonJS(extension_exports);
var import_fs = __toESM(require("fs"));
var import_path = __toESM(require("path"));
const playwrightExtensionId = "mmlmfjhmonkocbjadbfplnigmagldckm";
const playwrightExtensionInstallUrl = `https://chromewebstore.google.com/detail/playwright-extension/${playwrightExtensionId}`;
async function listProfileDirectories(userDataDir) {
  let entries;
  try {
    entries = await import_fs.default.promises.readdir(userDataDir);
  } catch {
    return [];
  }
  const profiles = entries.filter((entry) => entry === "Default" || /^Profile \d+$/.test(entry));
  profiles.sort((a, b) => profileRank(a) - profileRank(b));
  return profiles;
}
function profileRank(profile) {
  return profile === "Default" ? -1 : parseInt(profile.slice("Profile ".length), 10);
}
async function readLocalStateProfile(userDataDir) {
  try {
    const localState = JSON.parse(await import_fs.default.promises.readFile(import_path.default.join(userDataDir, "Local State"), "utf-8"));
    return localState?.profile;
  } catch {
    return void 0;
  }
}
async function listBrowserProfiles(userDataDir) {
  const [dirNames, localStateProfile] = await Promise.all([
    listProfileDirectories(userDataDir),
    readLocalStateProfile(userDataDir)
  ]);
  return await Promise.all(dirNames.map(async (dirName) => ({
    dirName,
    name: profileDisplayName(localStateProfile?.info_cache?.[dirName]) ?? dirName,
    extensionInstalled: await isExtensionInstalledInProfile(import_path.default.join(userDataDir, dirName))
  })));
}
function profileDisplayName(info) {
  const name = nonEmptyString(info?.name);
  const email = nonEmptyString(info?.user_name);
  if (!email)
    return name;
  const accountName = nonEmptyString(info?.gaia_name) ?? name;
  return accountName ? `${accountName} (${email})` : email;
}
function nonEmptyString(value) {
  return typeof value === "string" && value ? value : void 0;
}
async function isExtensionInstalledInProfile(profileDir) {
  if (await pathExists(import_path.default.join(profileDir, "Extensions", playwrightExtensionId)))
    return true;
  for (const fileName of ["Preferences", "Secure Preferences"]) {
    if (await hasExtensionSettingsRecord(import_path.default.join(profileDir, fileName)))
      return true;
  }
  return false;
}
async function hasExtensionSettingsRecord(prefsPath) {
  let prefs;
  try {
    prefs = JSON.parse(await import_fs.default.promises.readFile(prefsPath, "utf-8"));
  } catch {
    return false;
  }
  const record = prefs?.extensions?.settings?.[playwrightExtensionId];
  return !!record && typeof record === "object" && Object.keys(record).length > 0;
}
async function pathExists(p) {
  try {
    await import_fs.default.promises.access(p);
    return true;
  } catch {
    return false;
  }
}
// Annotate the CommonJS export names for ESM import in node:
0 && (module.exports = {
  isExtensionInstalledInProfile,
  listBrowserProfiles,
  playwrightExtensionId,
  playwrightExtensionInstallUrl
});
