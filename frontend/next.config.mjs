/** @type {import('next').NextConfig} */
const nextConfig = {
  // `standalone` output is consumed by the Dockerfile `prod` target
  // (frontend/Dockerfile); `reactCompiler` enables React Compiler transforms.
  output: "standalone",
  reactCompiler: true,
};

export default nextConfig;
