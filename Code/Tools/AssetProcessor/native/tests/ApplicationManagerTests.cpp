/*
 * Copyright (c) Contributors to the Open 3D Engine Project.
 * For complete copyright and license terms please see the LICENSE at the root of this distribution.
 *
 * SPDX-License-Identifier: Apache-2.0 OR MIT
 *
 */

#include "ApplicationManagerTests.h"

#include <QCoreApplication>
#include <tests/assetmanager/MockAssetProcessorManager.h>
#include <tests/assetmanager/MockFileProcessor.h>
#include <AzToolsFramework/Archive/ArchiveComponent.h>
#include <native/FileWatcher/FileWatcher.h>
#include <native/utilities/AssetServerHandler.h>
#include <native/resourcecompiler/rcjob.h>
#include <AzCore/Utils/Utils.h>
#include <AzCore/Settings/SettingsRegistryImpl.h>
#include <unittests/UnitTestUtils.h>
#include <native/unittests/MockConnectionHandler.h>
#include <AzCore/Debug/TraceMessageBus.h>
#include <AzCore/std/smart_ptr/make_shared.h>
#include <AzCore/std/string/string_view.h>
#include <native/assetprocessor.h>

namespace UnitTests
{
    void ApplicationManagerTest::SetUp()
    {
        LeakDetectionFixture::SetUp();

        AZ::IO::Path assetRootDir(m_databaseLocationListener.GetAssetRootDir());

        // We need a QCoreApplication to run the event loop
        int argc = 0;
        m_coreApplication = AZStd::make_unique<QCoreApplication>(argc, nullptr);

        m_applicationManager = AZStd::make_unique<MockBatchApplicationManager>(&argc, nullptr);
        m_applicationManager->m_platformConfiguration = new AssetProcessor::PlatformConfiguration{ nullptr };
        m_applicationManager->m_fileStateCache = AZStd::make_unique<AssetProcessor::FileStateCache>();

        m_mockAPM = AZStd::make_unique<MockAssetProcessorManager>(m_applicationManager->m_platformConfiguration, nullptr);
        m_applicationManager->m_assetProcessorManager = m_mockAPM.get();

        AZStd::vector<AssetBuilderSDK::PlatformInfo> platforms;
        m_applicationManager->m_platformConfiguration->EnablePlatform(AssetBuilderSDK::PlatformInfo{ "pc", { "tag" } });
        m_applicationManager->m_platformConfiguration->PopulatePlatformsForScanFolder(platforms);
        m_applicationManager->m_platformConfiguration->AddScanFolder(
            AssetProcessor::ScanFolderInfo{ assetRootDir.c_str(), "test", "test", true, true, platforms });

        m_apmThread = AZStd::make_unique<QThread>(nullptr);
        m_apmThread->setObjectName("APM Thread");
        m_applicationManager->m_assetProcessorManager->moveToThread(m_apmThread.get());
        m_apmThread->start();

        m_fileProcessorThread = AZStd::make_unique<QThread>(nullptr);
        m_fileProcessorThread->setObjectName("File Processor Thread");
        auto fileProcessor = AZStd::make_unique<MockFileProcessor>(m_applicationManager->m_platformConfiguration);
        fileProcessor->moveToThread(m_fileProcessorThread.get());
        m_mockFileProcessor = fileProcessor.get();
        m_applicationManager->m_fileProcessor = AZStd::move(fileProcessor); // The manager is taking ownership
        m_fileProcessorThread->start();

        m_applicationManager->InitUuidManager();

        auto fileWatcher = AZStd::make_unique<FileWatcher>();
        m_fileWatcher = fileWatcher.get();

        // This is what we're testing, it will set up connections between the fileWatcher and the 2 QObject handlers we'll check
        m_applicationManager->InitFileMonitor(AZStd::move(fileWatcher)); // The manager is going to take ownership of the file watcher

        m_applicationManager->InitUuidManager();
    }

    void ApplicationManagerTest::TearDown()
    {
        m_applicationManager->DestroyFileMonitor();

        m_apmThread->quit();
        m_fileProcessorThread->quit();
        m_apmThread->wait();
        m_fileProcessorThread->wait();
        m_mockAPM = nullptr;

        LeakDetectionFixture::TearDown();
    }

    namespace
    {
        // Observe the real diagnostic rather than relying on a TestRunner trace redirector
        // being installed by this fixture. Keep the messages visible in the verification logs.
        class RetryTestTrace final : public AZ::Debug::TraceMessageBus::Handler
        {
        public:
            RetryTestTrace()
            {
                BusConnect();
            }

            ~RetryTestTrace() override
            {
                BusDisconnect();
            }

            bool OnPreError(
                const char* window, const char* /*file*/, int /*line*/, const char* /*function*/, const char* message) override
            {
                if (AZStd::string_view(window) == "Builder" &&
                    AZStd::string_view(message).starts_with("BuildLost connection to asset builder "))
                {
                    ++m_lostConnectionCount;
                }
                else
                {
                    ADD_FAILURE() << window << ": " << message;
                }
                return false;
            }

            bool OnPreAssert(const char* /*file*/, int /*line*/, const char* /*function*/, const char* message) override
            {
                ADD_FAILURE() << message;
                return false;
            }

            int m_lostConnectionCount = 0;
        };

        // Start connected, then simulate the connection disappearing while a request is in flight.
        class RetryTestBuilder final : public AssetProcessor::Builder
        {
        public:
            RetryTestBuilder(const AssetUtilities::QuitListener& quitListener, AZ::u32 connectionId)
                : Builder(quitListener, AZ::Uuid::CreateRandom())
            {
                m_connectionId = connectionId;
            }

            void Disconnect()
            {
                m_connectionId = 0;
            }
        };

        class RetryTestConnection final : public AssetProcessor::MockConnectionHandler
        {
        public:
            explicit RetryTestConnection(RetryTestBuilder& builder)
                : m_builder(builder)
            {
                BusConnect(builder.GetConnectionId());
            }

            unsigned int SendRequest(
                const AzFramework::AssetSystem::BaseAssetProcessorMessage& /*message*/,
                const AssetProcessor::ConnectionBusTraits::ResponseCallback& /*callback*/) override
            {
                ++m_requestCount;
                m_builder.Disconnect();
                return 1;
            }

            int m_requestCount = 0;

        private:
            RetryTestBuilder& m_builder;
        };

        class RetryTestBuilderManager final : public AssetProcessor::BuilderManagerBus::Handler
        {
        public:
            explicit RetryTestBuilderManager(AssetProcessor::BuilderPurpose purpose)
                : m_purpose(purpose)
            {
                BusConnect();
            }

            ~RetryTestBuilderManager() override
            {
                BusDisconnect();
            }

            AssetProcessor::BuilderRef GetBuilder(AssetProcessor::BuilderPurpose purpose) override
            {
                EXPECT_EQ(purpose, m_purpose);
                const size_t index = m_acquisitionCount++;
                if (index < m_builders.size())
                {
                    return AssetProcessor::BuilderRef(m_builders[index]);
                }
                return {};
            }

            AZStd::vector<AZStd::shared_ptr<RetryTestBuilder>> m_builders;
            size_t m_acquisitionCount = 0;

        private:
            AssetProcessor::BuilderPurpose m_purpose;
        };
    } // namespace

    class ExternalBuilderRetryTest : public ApplicationManagerTest
    {
    protected:
        void RunLostConnectionTest(
            AssetProcessor::BuilderPurpose purpose, int builderCount, int expectedRequests, int expectedAcquisitions)
        {
            AssetUtilities::QuitListener quitListener;
            RetryTestBuilderManager builderManager(purpose);
            AZStd::vector<AZStd::unique_ptr<RetryTestConnection>> connections;
            for (int index = 0; index < builderCount; ++index)
            {
                auto builder = AZStd::make_shared<RetryTestBuilder>(quitListener, static_cast<AZ::u32>(index + 1));
                connections.push_back(AZStd::make_unique<RetryTestConnection>(*builder));
                builderManager.m_builders.push_back(AZStd::move(builder));
            }

            AssetBuilderSDK::AssetBuilderDesc desc;
            desc.m_name = "External builder retry test";
            desc.m_busId = AZ::Uuid::CreateRandom();
            desc.m_builderType = AssetBuilderSDK::AssetBuilderDesc::AssetBuilderType::External;
            m_applicationManager->RegisterBuilderInformation(desc);
            AssetBuilderSDK::AssetBuilderDesc registeredDesc;
            ASSERT_TRUE(m_applicationManager->FindBuilderInformation(desc.m_busId, registeredDesc));

            RetryTestTrace trace;
            if (purpose == AssetProcessor::BuilderPurpose::CreateJobs)
            {
                AssetBuilderSDK::CreateJobsRequest request;
                AssetBuilderSDK::CreateJobsResponse response;
                ASSERT_TRUE(registeredDesc.m_createJobFunction);
                registeredDesc.m_createJobFunction(request, response);
                EXPECT_EQ(response.m_result, AssetBuilderSDK::CreateJobsResultCode::Failed);
                EXPECT_TRUE(response.m_createJobOutputs.empty());
            }
            else
            {
                AssetBuilderSDK::ProcessJobRequest request;
                AssetBuilderSDK::ProcessJobResponse response;
                ASSERT_TRUE(registeredDesc.m_processJobFunction);
                registeredDesc.m_processJobFunction(request, response);
                EXPECT_EQ(response.m_resultCode, AssetBuilderSDK::ProcessJobResult_Failed);
                EXPECT_TRUE(response.m_outputProducts.empty());
            }

            // A failed replacement acquisition is distinct from reaching the platform retry limit.
            EXPECT_EQ(builderManager.m_acquisitionCount, static_cast<size_t>(expectedAcquisitions));
            for (size_t index = 0; index < connections.size(); ++index)
            {
                EXPECT_EQ(connections[index]->m_requestCount, index < static_cast<size_t>(expectedRequests) ? 1 : 0);
            }
#if defined(AZ_ENABLE_TRACING)
            EXPECT_EQ(trace.m_lostConnectionCount, expectedRequests);
#endif
        }
    };

    TEST_F(ExternalBuilderRetryTest, CreateJobs_NoReplacementBuilder_ReturnsFailure)
    {
        RunLostConnectionTest(AssetProcessor::BuilderPurpose::CreateJobs, 1, 1, 2);
    }

    TEST_F(ExternalBuilderRetryTest, ProcessJob_NoReplacementBuilder_ReturnsFailure)
    {
        RunLostConnectionTest(AssetProcessor::BuilderPurpose::ProcessJob, 1, 1, 2);
    }

    TEST_F(ExternalBuilderRetryTest, CreateJobs_ReplacementBuilderAvailable_Retries)
    {
        constexpr int expectedAcquisitions = AssetProcessor::RetriesForJobLostConnection > 1 ? 3 : 2;
        RunLostConnectionTest(AssetProcessor::BuilderPurpose::CreateJobs, 2, 2, expectedAcquisitions);
    }

    TEST_F(ExternalBuilderRetryTest, ProcessJob_ReplacementBuilderAvailable_Retries)
    {
        constexpr int expectedAcquisitions = AssetProcessor::RetriesForJobLostConnection > 1 ? 3 : 2;
        RunLostConnectionTest(AssetProcessor::BuilderPurpose::ProcessJob, 2, 2, expectedAcquisitions);
    }

    TEST_F(ExternalBuilderRetryTest, CreateJobs_RetryLimitReached_LeavesSpareBuilderUnused)
    {
        constexpr int maxAttempts = AssetProcessor::RetriesForJobLostConnection + 1;
        RunLostConnectionTest(AssetProcessor::BuilderPurpose::CreateJobs, maxAttempts + 1, maxAttempts, maxAttempts);
    }

    TEST_F(ExternalBuilderRetryTest, ProcessJob_RetryLimitReached_LeavesSpareBuilderUnused)
    {
        constexpr int maxAttempts = AssetProcessor::RetriesForJobLostConnection + 1;
        RunLostConnectionTest(AssetProcessor::BuilderPurpose::ProcessJob, maxAttempts + 1, maxAttempts, maxAttempts);
    }

    using BatchApplicationManagerTest = ::UnitTest::LeakDetectionFixture;

    TEST_F(ApplicationManagerTest, FileWatcherEventsTriggered_ProperlySignalledOnCorrectThread_SUITE_sandbox)
    {
        AZ::IO::Path assetRootDir(m_databaseLocationListener.GetAssetRootDir());

        Q_EMIT m_fileWatcher->fileAdded((assetRootDir / "test").c_str());
        Q_EMIT m_fileWatcher->fileModified((assetRootDir / "test2").c_str());
        Q_EMIT m_fileWatcher->fileRemoved((assetRootDir / "test3").c_str());

        EXPECT_TRUE(m_mockAPM->m_events[Added].WaitAndCheck()) << "APM Added event failed";
        EXPECT_TRUE(m_mockAPM->m_events[Modified].WaitAndCheck()) << "APM Modified event failed";
        EXPECT_TRUE(m_mockAPM->m_events[Deleted].WaitAndCheck()) << "APM Deleted event failed";

        EXPECT_TRUE(m_mockFileProcessor->m_events[Added].WaitAndCheck()) << "File Processor Added event failed";
        EXPECT_TRUE(m_mockFileProcessor->m_events[Deleted].WaitAndCheck()) << "File Processor Deleted event failed";
    }

    TEST(AssetProcessorAZApplicationTest, AssetProcessorAZApplication_ArchiveComponent_Exists)
    {
        int argc = 0;
        AssetProcessorAZApplication assetProcessorAZApplication {&argc, nullptr};
        auto componentList = assetProcessorAZApplication.GetRequiredSystemComponents();
        auto iterator = AZStd::find(componentList.begin(), componentList.end(), azrtti_typeid<AzToolsFramework::ArchiveComponent>());
        EXPECT_NE(iterator, componentList.end()) << "AzToolsFramework::ArchiveComponent is not a required component";
    }

    TEST(AssetProcessorAssetServerHandler, AssetServerHandler_FutureCalls_FailsNoExceptions)
    {
        char executablePath[AZ_MAX_PATH_LEN];
        AZ::Utils::GetExecutablePath(executablePath, AZ_MAX_PATH_LEN);

        struct MockAssetServerInfoBus final
            : public AssetProcessor::AssetServerInfoBus::Handler
        {
            explicit MockAssetServerInfoBus(const char* filename)
                : m_filename(filename)
            {
                AssetProcessor::AssetServerInfoBus::Handler::BusConnect();
            }

            ~MockAssetServerInfoBus()
            {
                AssetProcessor::AssetServerInfoBus::Handler::BusDisconnect();
            }

            const AZStd::string& ComputeArchiveFilePath(const AssetProcessor::BuilderParams&) override
            {
                return m_filename;
            }

            AZStd::string m_filename;
        };

        AssetProcessor::JobDetails jobDetails;
        jobDetails.m_jobEntry.m_sourceFileUUID = AZ::Uuid::CreateRandom();
        jobDetails.m_checkServer = true;

        AssetProcessor::RCJob rcJob;
        rcJob.Init(jobDetails);

        AssetProcessor::BuilderParams buildParams { &rcJob };
        buildParams.m_processJobRequest.m_sourceFile = executablePath;
        buildParams.m_serverKey = "fake.product";

        // These should fail, but not throw an exception

        // mock storing an archive
        {
            MockAssetServerInfoBus mockAssetServerInfoBus("fake.asset");
            AssetProcessor::AssetServerHandler assetServerHandler{};
            AZStd::vector<AZStd::string> files({ buildParams.m_serverKey.toUtf8().toStdString().c_str() });
            EXPECT_FALSE(assetServerHandler.StoreJobResult(buildParams, files));
        }

        // mock retrieving an archive
        {
            MockAssetServerInfoBus mockAssetServerInfoBus(executablePath);
            AssetProcessor::AssetServerHandler assetServerHandler{};
            EXPECT_FALSE(assetServerHandler.RetrieveJobResult(buildParams));
        }
    }
}
