import Foundation
import Security

// Usage: aop-keychain <set|get|delete> <device-id>
// Secret bytes are read from stdin for `set`; stdout carries the secret for `get`.
// This keeps the device key out of argv and out of process listings.

let args = CommandLine.arguments
guard args.count >= 3 else {
    FileHandle.standardError.write(Data("usage: aop-keychain set|get|delete <device-id>\n".utf8))
    exit(64)
}
let action = args[1]
let account = args[2]
let service = "aop-terminal"

func baseQuery() -> [String: Any] {
    return [
        kSecClass as String: kSecClassGenericPassword,
        kSecAttrService as String: service,
        kSecAttrAccount as String: account
    ]
}

func fail(_ message: String, _ code: Int32) -> Never {
    FileHandle.standardError.write(Data((message + "\n").utf8))
    exit(code)
}

switch action {
case "set":
    let secret = FileHandle.standardInput.readDataToEndOfFile()
    guard !secret.isEmpty else { fail("empty secret", 64) }
    SecItemDelete(baseQuery() as CFDictionary)
    var item = baseQuery()
    item[kSecValueData as String] = secret
    item[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlock
    let status = SecItemAdd(item as CFDictionary, nil)
    if status != errSecSuccess { fail("SecItemAdd failed: \(status)", 1) }
    exit(0)

case "get":
    var query = baseQuery()
    query[kSecReturnData as String] = true
    query[kSecMatchLimit as String] = kSecMatchLimitOne
    var result: CFTypeRef?
    let status = SecItemCopyMatching(query as CFDictionary, &result)
    if status == errSecItemNotFound { exit(44) }
    if status != errSecSuccess { fail("SecItemCopyMatching failed: \(status)", 1) }
    guard let data = result as? Data else { fail("invalid keychain item", 1) }
    FileHandle.standardOutput.write(data)
    exit(0)

case "delete":
    let status = SecItemDelete(baseQuery() as CFDictionary)
    if status == errSecSuccess || status == errSecItemNotFound { exit(0) }
    fail("SecItemDelete failed: \(status)", 1)

default:
    fail("unknown action", 64)
}
