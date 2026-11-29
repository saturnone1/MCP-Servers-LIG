FROM mcr.microsoft.com/dotnet/sdk:10.0 AS build
WORKDIR /src
COPY src/*.csproj ./
RUN dotnet restore
COPY src/ ./
RUN dotnet publish -c Release -o /app /p:UseAppHost=false

FROM mcr.microsoft.com/dotnet/aspnet:10.0-noble-chiseled
WORKDIR /app
ENV ASPNETCORE_URLS=http://0.0.0.0:8080 \
    HARBOR_BASE_URL=http://harbor.local \
    MCP_ENABLE_HARBOR_WRITES=true
COPY --from=build /app ./
EXPOSE 8080
USER 1654
ENTRYPOINT ["dotnet", "McpHarbor.dll"]
