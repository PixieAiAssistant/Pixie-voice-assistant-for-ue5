# meshoptimizer 0.25 (MIT)
Keep LICENSE.txt with normopt.dll. Windows x64, MSVC 18 toolchain, unmodified simplifier.cpp and meshoptimizer.h from meshoptimizer. Build in an x64 developer prompt:

    cl /LD /O2 /EHsc simplifier.cpp /link /out:normopt.dll /export:meshopt_simplifyWithAttributes

Input SHA-256 (cpp then header)

    A92ACA2FA4A0E8E1ACA91DBDD23B1C92A1EC2FF748A0827CE47CC8FB940477E8
    C896A6D31DAE787202172098E560EEEF7780519E5CA085CF1A03E3F07EF0BB8A

Review rebuilt binaries before updating the hash in surface_reduce.py.
